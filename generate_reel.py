import os
import json
import asyncio
import textwrap
import subprocess
import datetime
import feedparser
import requests
import edge_tts
from google import genai
from PIL import Image, ImageDraw, ImageFont

# ---------------- CONFIGURATION ----------------
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
WATERMARK = os.environ.get("WATERMARK", "@your_gk_page")

VOICE = "hi-IN-MadhurNeural"  # Hindi Male Voice
WIDTH, HEIGHT = 1080, 1920
OUT_DIR = "build"
os.makedirs(OUT_DIR, exist_ok=True)

# Devanagari Font paths (GitHub Ubuntu runner installs fonts-noto-core)
FONT_BOLD = "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf"
FONT_REG = "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf"

if not os.path.exists(FONT_BOLD):
    FONT_BOLD = FONT_REG


# ---------------- 1. FETCH FREE RSS NEWS ----------------
def fetch_current_affairs():
    feeds = [
        "https://feeds.feedburner.com/catoday",
        "https://www.affairscloud.com/feed/",
    ]
    items = []
    for url in feeds:
        try:
            d = feedparser.parse(url)
            for entry in d.entries[:15]:
                title = entry.get("title", "").strip()
                summary = entry.get("summary", "").strip()[:300]
                if title:
                    items.append(f"- {title}: {summary}")
        except Exception as e:
            print(f"Feed error ({url}): {e}")
    return "\n".join(items[:35])


# ---------------- 2. GENERATE HINDI MCQs VIA GEMINI ----------------
def generate_mcqs(raw_news):
    client = genai.Client(api_key=GEMINI_API_KEY)
    today_str = datetime.datetime.now().strftime("%d %B %Y")

    prompt = f"""
आप SSC, Railway (RRB NTPC/Group D) और Banking परीक्षाओं के विशेषज्ञ शिक्षक हैं।
नीचे आज ({today_str}) की ताज़ा ख़बरें दी गई हैं:

{raw_news}

इन ख़बरों (और यदि कम पड़ें तो ज़रूरी Static GK) के आधार पर कुल 10 सबसे महत्वपूर्ण MCQ प्रश्न शुद्ध हिंदी में बनाइए।
राजनीति, क्राइम या बेकार की ख़बरें छोड़ दीजिए। केवल परीक्षा में आने लायक फैक्ट्स (नियुक्तियाँ, पुरस्कार, खेल, योजनाएँ, सैन्य अभ्यास, दिवस, सूचकांक, GI टैग) चुनें।

आउटपुट केवल वैध JSON Array के रूप में दें, कोई अतिरिक्त टेक्स्ट नहीं:
[
  {{
    "q": "प्रश्न यहाँ लिखें?",
    "options": ["ऑप्शन A", "ऑप्शन B", "ऑप्शन C", "ऑप्शन D"],
    "answer_index": 0,
    "explanation": "1 छोटी लाइन में सटीक व्याख्या।"
  }}
]
"""
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
    )
    text = response.text.strip()
    if text.startswith("```"):
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]
    return json.loads(text.strip())


# ---------------- 3. GENERATE AUDIO (EDGE-TTS) ----------------
async def tts_to_file(text, out_path):
    communicate = edge_tts.Communicate(text, VOICE, rate="+5%")
    await communicate.save(out_path)


def get_duration(file_path):
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", file_path
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return float(res.stdout.strip())


def generate_tick_audio(out_path, duration=5.0):
    # Subtle tick sound every 1 second for 5 seconds
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i",
        "aevalsrc='0.3*sin(2*PI*1000*t)*exp(-25*mod(t,1))':s=44100:d=" + str(duration),
        "-c:a", "aac", "-b:a", "128k", out_path
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------- 4. DRAW SLIDE IMAGES (PILLOW) ----------------
def load_font(path, size):
    try:
        return ImageFont.truetype(path, size)
    except Exception:
        return ImageFont.load_default()


def draw_rounded_rect(draw, xy, radius, fill, outline=None, width=2):
    draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)


def render_slide(q_idx, total, item, mode="question", countdown_num=None, out_path="slide.png"):
    # Dark Navy Minimalist Theme with Gold Accents
    img = Image.new("RGB", (WIDTH, HEIGHT), (12, 16, 28))
    draw = ImageDraw.Draw(img)

    # Top Header Bar
    draw_rounded_rect(draw, [60, 80, WIDTH - 60, 180], radius=24, fill=(24, 32, 54), outline=(212, 175, 55), width=2)
    today_label = datetime.datetime.now().strftime("%d %b %Y")
    f_header = load_font(FONT_BOLD, 38)
    draw.text((100, 108), f"Daily Current Affairs | {today_label}", font=f_header, fill=(255, 215, 100))

    # Question Counter Badge
    f_badge = load_font(FONT_BOLD, 34)
    draw_rounded_rect(draw, [60, 220, 320, 285], radius=16, fill=(212, 175, 55))
    draw.text((95, 232), f"प्रश्न {q_idx} / {total}", font=f_badge, fill=(12, 16, 28))

    # Question Card
    draw_rounded_rect(draw, [60, 315, WIDTH - 60, 690], radius=30, fill=(20, 27, 45), outline=(60, 75, 110), width=3)
    f_q = load_font(FONT_BOLD, 48)
    wrapped_q = textwrap.wrap(item["q"], width=28)
    y_q = 365
    for line in wrapped_q[:5]:
        draw.text((105, y_q), line, font=f_q, fill=(255, 255, 255))
        y_q += 68

    # Options (A, B, C, D)
    labels = ["A", "B", "C", "D"]
    f_opt = load_font(FONT_BOLD, 40)
    y_opt = 740
    ans_idx = item["answer_index"]

    for i, opt_text in enumerate(item["options"][:4]):
        is_correct = (mode == "answer" and i == ans_idx)
        bg = (22, 128, 70) if is_correct else (26, 35, 58)
        border = (74, 222, 128) if is_correct else (70, 88, 125)
        draw_rounded_rect(draw, [60, y_opt, WIDTH - 60, y_opt + 130], radius=22, fill=bg, outline=border, width=3)

        # Circle label
        circle_bg = (255, 255, 255) if is_correct else (212, 175, 55)
        draw.ellipse([90, y_opt + 25, 170, y_opt + 105], fill=circle_bg)
        draw.text((117, y_opt + 39), labels[i], font=load_font(FONT_BOLD, 40), fill=(12, 16, 28))

        # Option text
        opt_short = textwrap.wrap(opt_text, width=30)[0]
        draw.text((200, y_opt + 42), opt_short, font=f_opt, fill=(255, 255, 255))
        y_opt += 155

    # Bottom Area: Countdown Bar OR Explanation
    if mode == "countdown" and countdown_num is not None:
        # Progress Bar
        bar_x, bar_y, bar_w, bar_h = 100, 1430, WIDTH - 200, 36
        draw_rounded_rect(draw, [bar_x, bar_y, bar_x + bar_w, bar_y + bar_h], radius=18, fill=(40, 50, 75))
        fill_w = int(bar_w * (countdown_num / 5.0))
        if fill_w > 0:
            bar_color = (239, 68, 68) if countdown_num <= 2 else (250, 204, 21)
            draw_rounded_rect(draw, [bar_x, bar_y, bar_x + fill_w, bar_y + bar_h], radius=18, fill=bar_color)

        f_cd = load_font(FONT_BOLD, 90)
        draw.text((WIDTH // 2 - 28, 1490), str(countdown_num), font=f_cd, fill=(255, 255, 255))

    elif mode == "answer":
        draw_rounded_rect(draw, [60, 1390, WIDTH - 60, 1640], radius=24, fill=(18, 45, 36), outline=(74, 222, 128), width=3)
        draw.text((100, 1420), "✅ व्याख्या (Explanation):", font=load_font(FONT_BOLD, 34), fill=(134, 239, 172))
        f_exp = load_font(FONT_REG, 36)
        y_exp = 1480
        for line in textwrap.wrap(item["explanation"], width=36)[:3]:
            draw.text((100, y_exp), line, font=f_exp, fill=(240, 255, 244))
            y_exp += 50

    # Watermark Footer
    f_wm = load_font(FONT_BOLD, 34)
    draw.text((WIDTH // 2 - 140, 1790), WATERMARK, font=f_wm, fill=(160, 175, 205))

    img.save(out_path)


# ---------------- 5. BUILD FULL VIDEO SEGMENTS ----------------
def img_audio_to_mp4(img_path, audio_path, out_mp4):
    dur = get_duration(audio_path)
    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-i", img_path,
        "-i", audio_path,
        "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        "-t", f"{dur:.3f}", "-shortest",
        "-r", "24", out_mp4
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


async def build_reel(mcqs):
    tick_aac = os.path.join(OUT_DIR, "tick.aac")
    generate_tick_audio(tick_aac, duration=5.0)

    segments = []
    total = len(mcqs)
    labels = ["ए", "बी", "सी", "डी"]

    for idx, item in enumerate(mcqs, start=1):
        print(f"Rendering Q{idx}/{total}...")
        prefix = os.path.join(OUT_DIR, f"q{idx}")

        # A) Question + Options
        q_img = f"{prefix}_q.png"
        q_mp3 = f"{prefix}_q.mp3"
        q_mp4 = f"{prefix}_q.mp4"
        render_slide(idx, total, item, mode="question", out_path=q_img)
        q_spoken = f"प्रश्न {idx}। {item['q']}। ऑप्शन ए, {item['options'][0]}। बी, {item['options'][1]}। सी, {item['options'][2]}। डी, {item['options'][3]}।"
        await tts_to_file(q_spoken, q_mp3)
        img_audio_to_mp4(q_img, q_mp3, q_mp4)
        segments.append(q_mp4)

        # B) 5-second Countdown (1 sec per frame + tick audio)
        cd_concat_txt = f"{prefix}_cd.txt"
        cd_mp4 = f"{prefix}_cd.mp4"
        with open(cd_concat_txt, "w") as f:
            for sec in [5, 4, 3, 2, 1]:
                c_img = f"{prefix}_c{sec}.png"
                render_slide(idx, total, item, mode="countdown", countdown_num=sec, out_path=c_img)
                f.write(f"file '{os.path.abspath(c_img)}'\n")
                f.write("duration 1\n")
            f.write(f"file '{os.path.abspath(f'{prefix}_c1.png')}'\n")

        cmd_cd = [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", cd_concat_txt,
            "-i", tick_aac, "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-t", "5", "-r", "24", cd_mp4
        ]
        subprocess.run(cmd_cd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        segments.append(cd_mp4)

        # C) Answer + Explanation
        a_img = f"{prefix}_a.png"
        a_mp3 = f"{prefix}_a.mp3"
        a_mp4 = f"{prefix}_a.mp4"
        render_slide(idx, total, item, mode="answer", out_path=a_img)
        ans_i = item["answer_index"]
        a_spoken = f"सही जवाब है, ऑप्शन {labels[ans_i]}, {item['options'][ans_i]}। {item['explanation']}"
        await tts_to_file(a_spoken, a_mp3)
        img_audio_to_mp4(a_img, a_mp3, a_mp4)
        segments.append(a_mp4)

    # Concatenate all segments
    list_file = os.path.join(OUT_DIR, "all_segments.txt")
    with open(list_file, "w") as f:
        for seg in segments:
            f.write(f"file '{os.path.abspath(seg)}'\n")

    final_mp4 = "daily_gk_reel.mp4"
    cmd_final = [
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_file,
        "-c", "copy", final_mp4
    ]
    subprocess.run(cmd_final, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return final_mp4


# ---------------- 6. SEND TO TELEGRAM WITH APPROVE BUTTON ----------------
def send_to_telegram(video_path):
    today_label = datetime.datetime.now().strftime("%d %B %Y")
    caption = (
        f"🎯 Daily Current Affairs & Static GK ({today_label})\n\n"
        f"📚 SSC / Railway / Banking Special\n"
        f"👇 नीचे दिए गए बटन से वीडियो Approve या Reject करें:"
    )
    reply_markup = json.dumps({
        "inline_keyboard": [[
            {"text": "✅ Approve & Post", "callback_data": "approve_reel"},
            {"text": "❌ Reject", "callback_data": "reject_reel"}
        ]]
    })
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendVideo"
    with open(video_path, "rb") as video:
        res = requests.post(
            url,
            data={
                "chat_id": TELEGRAM_CHAT_ID,
                "caption": caption,
                "reply_markup": reply_markup,
                "supports_streaming": "true",
            },
            files={"video": video},
            timeout=120,
        )
    print("Telegram response:", res.status_code, res.text[:200])


# ---------------- MAIN ----------------
async def main():
    print("1. Fetching RSS feeds...")
    raw_news = fetch_current_affairs()
    print("2. Generating MCQs via Gemini...")
    mcqs = generate_mcqs(raw_news)
    print(f"   Generated {len(mcqs)} questions.")
    print("3. Building 9:16 video reel...")
    final_video = await build_reel(mcqs)
    print("4. Sending to Telegram...")
    send_to_telegram(final_video)
    print("Done!")


if __name__ == "__main__":
    asyncio.run(main())
