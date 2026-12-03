import os
import re
import uuid
import textwrap
import urllib.parse
import httpx
import edge_tts
import subprocess
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from PIL import Image, ImageDraw, ImageFont

app = FastAPI()

FONT_PATH = "/usr/share/fonts/truetype/tlwg/Garuda-Bold.ttf"
if not os.path.exists(FONT_PATH):
    FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


class ReelsRequest(BaseModel):
    topic: str = "AI Automation"
    node1: str = "Trigger"
    node2: str = "AI Agent"
    node3: str = "Auto Post"
    script: str
    voice: str = "th-TH-NiwatNeural"
    rate: str = "+5%"


class MultiSceneRequest(BaseModel):
    topic: str = "AI Automation"
    scene1_text: str
    scene1_prompt: str
    scene2_text: str
    scene2_prompt: str
    scene3_text: str
    scene3_prompt: str
    scene4_text: str
    scene4_prompt: str
    voice: str = "th-TH-NiwatNeural"
    rate: str = "+5%"


def get_audio_duration(audio_path: str) -> float:
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", audio_path
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return max(float(res.stdout.strip()), 2.0)
    except Exception:
        return 10.0


def create_fallback_bg(img_path: str, title: str, scene_num: int):
    img = Image.new("RGB", (720, 1280), color=(15, 23, 42))
    draw = ImageDraw.Draw(img)
    for y in range(0, 1280, 40):
        draw.line([(0, y), (720, y)], fill=(30, 41, 59), width=1)
    for x in range(0, 720, 40):
        draw.line([(x, 0), (x, 1280)], fill=(30, 41, 59), width=1)
    try:
        font = ImageFont.truetype(FONT_PATH, 42)
    except Exception:
        font = ImageFont.load_default()
    wrapped = textwrap.fill(f"Scene {scene_num}: {title}", width=22)
    draw.multiline_text((60, 560), wrapped, fill=(56, 189, 248), font=font, align="center")
    img.save(img_path)


def add_subtitle_overlay(raw_img_path: str, out_img_path: str, topic: str, subtitle_text: str):
    base = Image.open(raw_img_path).convert("RGBA").resize((720, 1280))
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # แถบหัวข้อด้านบน
    draw.rounded_rectangle([(30, 50), (690, 165)], radius=20, fill=(10, 15, 30, 210), outline=(56, 189, 248, 255), width=3)
    # แถบซับไตเติลด้านล่าง
    draw.rounded_rectangle([(30, 960), (690, 1210)], radius=24, fill=(10, 15, 30, 220), outline=(168, 85, 247, 255), width=3)

    try:
        font_topic = ImageFont.truetype(FONT_PATH, 32)
        font_sub = ImageFont.truetype(FONT_PATH, 30)
    except Exception:
        font_topic = ImageFont.load_default()
        font_sub = ImageFont.load_default()

    topic_lines = textwrap.wrap(topic, width=28)[:2]
    draw.multiline_text((55, 72), "\n".join(topic_lines), fill=(56, 189, 248, 255), font=font_topic)

    clean_sub = re.sub(r"\s+", " ", subtitle_text).strip()
    sub_lines = textwrap.wrap(clean_sub, width=30)[:4]
    draw.multiline_text((55, 985), "\n".join(sub_lines), fill=(255, 255, 255, 255), font=font_sub, spacing=8)

    combined = Image.alpha_composite(base, overlay).convert("RGB")
    combined.save(out_img_path, quality=92)


async def download_ai_image(prompt: str, save_path: str, topic: str, scene_num: int):
    encoded = urllib.parse.quote(f"{prompt}, vertical 9:16 portrait, high detail, no text")
    seed = uuid.uuid4().int % 999999
    url = f"https://pollinations.ai{encoded}?width=720&height=1280&nologo=true&seed={seed}"
    try:
        async with httpx.AsyncClient(timeout=45.0, follow_redirects=True) as client:
            resp = await client.get(url)
            if resp.status_code == 200 and len(resp.content) > 5000:
                with open(save_path, "wb") as f:
                    f.write(resp.content)
                return
    except Exception:
        pass
    create_fallback_bg(save_path, topic, scene_num)


@app.get("/")
@app.get("/health")
def health():
    return {"status": "ok", "service": "my-edge-tts-multiscene"}


@app.post("/v1/video/multiscene")
async def generate_multiscene_video(req: MultiSceneRequest):
    job_id = str(uuid.uuid4())[:8]
    work_dir = f"/tmp/job_{job_id}"
    os.makedirs(work_dir, exist_ok=True)

    scenes = [
        (req.scene1_text, req.scene1_prompt),
        (req.scene2_text, req.scene2_prompt),
        (req.scene3_text, req.scene3_prompt),
        (req.scene4_text, req.scene4_prompt),
    ]

    segment_files = []
    try:
        for idx, (sc_text, sc_prompt) in enumerate(scenes, start=1):
            audio_file = f"{work_dir}/audio_{idx}.mp3"
            raw_img = f"{work_dir}/raw_{idx}.jpg"
            final_img = f"{work_dir}/img_{idx}.jpg"
            seg_mp4 = f"{work_dir}/seg_{idx}.mp4"

            # 1. สร้างเสียงพากย์ไทยแต่ละฉาก
            communicate = edge_tts.Communicate(sc_text, req.voice, rate=req.rate)
            await communicate.save(audio_file)
            dur = get_audio_duration(audio_file)

            # 2. ดึงภาพ AI ฟรีจาก Pollinations.ai + ใส่หัวข้อและซับไตเติล
            await download_ai_image(sc_prompt, raw_img, req.topic, idx)
            add_subtitle_overlay(raw_img, final_img, req.topic, sc_text)

            # 3. สร้างคลิปพร้อมเอฟเฟกต์ซูมเข้า-ออก (Zoompan 24fps ประหยัด RAM)
            fps = 24
            total_frames = int(dur * fps) + 12
            if idx % 2 == 1:
                zp = f"zoompan=z='min(zoom+0.0008,1.15)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={total_frames}:s=720x1280:fps={fps}"
            else:
                zp = f"zoompan=z='if(lte(zoom,1.0),1.15,max(1.001,zoom-0.0008))':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={total_frames}:s=720x1280:fps={fps}"

            cmd = [
                "ffmpeg", "-y", "-loop", "1", "-i", final_img, "-i", audio_file,
                "-vf", zp,
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26",
                "-c:a", "aac", "-b:a", "128k", "-pix_fmt", "yuv420p",
                "-t", f"{dur:.2f}", seg_mp4
            ]
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            segment_files.append(seg_mp4)

        # 4. รวมทั้ง 4 ฉากเป็นไฟล์เดียว
        concat_list = f"{work_dir}/list.txt"
        with open(concat_list, "w") as f:
            for seg in segment_files:
                f.write(f"file '{seg}'\n")

        final_mp4 = f"/tmp/reels_{job_id}.mp4"
        concat_cmd = [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_list,
            "-c", "copy", final_mp4
        ]
        subprocess.run(concat_cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        return FileResponse(final_mp4, media_type="video/mp4", filename=f"reels_{job_id}.mp4")

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
