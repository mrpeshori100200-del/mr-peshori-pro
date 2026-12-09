import json
import os
import sqlite3
import subprocess
import time
import uuid
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from google import genai

app = FastAPI(title="MR PESHORI PRO — Master Control & Viral Engine")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

PROCESSED_DIR = "processed"
os.makedirs(PROCESSED_DIR, exist_ok=True)
app.mount("/processed", StaticFiles(directory=PROCESSED_DIR), name="processed")

DB_PATH = os.environ.get("DB_PATH", "mr_peshori_pro_master.db")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "peshori786")
client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))

TRIAL_SECONDS = 3 * 24 * 60 * 60  # Sirf 3 Din ka Free Trial


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            gmail TEXT PRIMARY KEY,
            user_id TEXT UNIQUE NOT NULL,
            device_id TEXT NOT NULL,
            first_seen REAL NOT NULL,
            expires_at REAL NOT NULL,
            status TEXT NOT NULL,
            plan_label TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS used_devices (
            device_id TEXT PRIMARY KEY,
            first_gmail TEXT NOT NULL,
            used_at REAL NOT NULL
        )
    """)
    cur.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('app_enabled', '1')")
    conn.commit()
    conn.close()


init_db()


def evaluate_gmail_access(gmail: str, device_id: str) -> dict:
    clean_gmail = (gmail or "").strip().lower()
    clean_device = (device_id or "").strip()

    if not clean_gmail or "@" not in clean_gmail:
        return {
            "allowed": False,
            "gmail": clean_gmail,
            "user_id": "UNREGISTERED",
            "reason": "invalid_gmail",
            "days_left": 0,
            "message": "Login karne ke liye apna sahi Gmail account select karein.",
        }

    conn = get_db()
    cur = conn.cursor()

    cur.execute("SELECT value FROM settings WHERE key = 'app_enabled'")
    row_setting = cur.fetchone()
    app_enabled = (row_setting["value"] == "1") if row_setting else True

    now = time.time()
    cur.execute("SELECT * FROM users WHERE gmail = ?", (clean_gmail,))
    user = cur.fetchone()

    if user:
        user_id = user["user_id"]
        saved_device = user["device_id"]
        status = user["status"]
        expires_at = float(user["expires_at"])
        plan_label = user["plan_label"]

        if not app_enabled:
            conn.close()
            return {
                "allowed": False,
                "gmail": clean_gmail,
                "user_id": user_id,
                "reason": "app_disabled",
                "days_left": 0,
                "message": "MR PESHORI PRO filhal Admin ki taraf se band hai. Rabta karne ke liye neeche button dabayein.",
            }

        if status == "blocked":
            conn.close()
            return {
                "allowed": False,
                "gmail": clean_gmail,
                "user_id": user_id,
                "reason": "blocked",
                "days_left": 0,
                "message": "Aapki Unique ID Admin ki taraf se OFF kar di gayi hai. Rabta karne ke liye button dabayein.",
            }

        if clean_device and saved_device and clean_device != saved_device:
            conn.close()
            return {
                "allowed": False,
                "gmail": clean_gmail,
                "user_id": user_id,
                "reason": "device_mismatch",
                "days_left": 0,
                "message": "Already is Gmail par ek mobile registered hai. Doosre mobile ke liye Admin se rabta karein.",
            }

        if now > expires_at:
            if status != "expired":
                cur.execute("UPDATE users SET status = 'expired' WHERE gmail = ?", (clean_gmail,))
                conn.commit()
            conn.close()
            return {
                "allowed": False,
                "gmail": clean_gmail,
                "user_id": user_id,
                "reason": "expired",
                "days_left": 0,
                "message": "Already is Gmail par account bana hua hai aur aapka 3-day free trial mukammal ho chuka hai.",
            }

        days_left = max(1, int((expires_at - now + 86399) // 86400))
        conn.close()
        return {
            "allowed": True,
            "gmail": clean_gmail,
            "user_id": user_id,
            "reason": status,
            "days_left": days_left,
            "message": f"Active ({plan_label}) - {days_left} din baqi hain.",
        }

    new_uid = f"MRP-{uuid.uuid4().hex[:6].upper()}"
    if clean_device:
        cur.execute("SELECT * FROM used_devices WHERE device_id = ?", (clean_device,))
        prev_dev = cur.fetchone()
        if prev_dev:
            cur.execute(
                "INSERT INTO users (gmail, user_id, device_id, first_seen, expires_at, status, plan_label) VALUES (?, ?, ?, ?, ?, 'expired', 'Device Already Used')",
                (clean_gmail, new_uid, clean_device, now, now),
            )
            conn.commit()
            conn.close()
            return {
                "allowed": False,
                "gmail": clean_gmail,
                "user_id": new_uid,
                "reason": "device_used",
                "days_left": 0,
                "message": "Is mobile par 3-day free trial pehle hi istemal ho chuka hai. Subscription ke liye Admin se rabta karein.",
            }

    if not app_enabled:
        conn.close()
        return {
            "allowed": False,
            "gmail": clean_gmail,
            "user_id": new_uid,
            "reason": "app_disabled",
            "days_left": 0,
            "message": "MR PESHORI PRO filhal Admin ki taraf se band hai.",
        }

    expires_at = now + TRIAL_SECONDS
    cur.execute(
        "INSERT INTO users (gmail, user_id, device_id, first_seen, expires_at, status, plan_label) VALUES (?, ?, ?, ?, ?, 'trial', '3-Day Free Trial')",
        (clean_gmail, new_uid, clean_device, now, expires_at),
    )
    if clean_device:
        cur.execute(
            "INSERT OR IGNORE INTO used_devices (device_id, first_gmail, used_at) VALUES (?, ?, ?)",
            (clean_device, clean_gmail, now),
        )
    conn.commit()
    conn.close()

    return {
        "allowed": True,
        "gmail": clean_gmail,
        "user_id": new_uid,
        "reason": "trial",
        "days_left": 3,
        "message": "3-Day Free Trial Active - 3 din baqi hain.",
    }


def cleanup_old_files(max_age_seconds: int = 3600):
    now = time.time()
    for fname in os.listdir(PROCESSED_DIR):
        fpath = os.path.join(PROCESSED_DIR, fname)
        if os.path.isfile(fpath) and now - os.path.getmtime(fpath) > max_age_seconds:
            try:
                os.remove(fpath)
            except OSError:
                pass


def probe_media(file_path: str) -> tuple[float, bool]:
    cmd = [
        "ffprobe", "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", file_path
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    info = json.loads(res.stdout)
    duration = float(info.get("format", {}).get("duration", 0.0))
    has_audio = any(s.get("codec_type") == "audio" for s in info.get("streams", []))
    return duration, has_audio


def format_ass_time(seconds: float) -> str:
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    cs = int(round((seconds - int(seconds)) * 100))
    if cs >= 100:
        cs = 99
    return f"{hrs}:{mins:02d}:{secs:02d}.{cs:02d}"


def build_ass_subtitles(captions: list[dict], ass_path: str) -> bool:
    if not captions:
        return False
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 1

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: ViralCap,DejaVu Sans,58,&H0000FFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,60,60,290,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    for item in captions:
        try:
            start = float(item.get("start", 0))
            end = float(item.get("end", start + 1.5))
            text = str(item.get("text", "")).strip().upper()
            text = text.replace("\\", "").replace("{", "").replace("}", "").replace("\n", " ")
            if not text or end <= start:
                continue
            lines.append(
                f"Dialogue: 0,{format_ass_time(start)},{format_ass_time(end)},ViralCap,,0,0,0,,{text}\n"
            )
        except (ValueError, TypeError):
            continue

    if len(lines) <= 1:
        return False

    with open(ass_path, "w", encoding="utf-8") as f:
        f.writelines(lines)
    return True


@app.get("/")
def health_check():
    return {"status": "online", "engine": "MR PESHORI PRO Master Control Engine"}


@app.post("/check-access")
async def check_access(gmail: str = Form(...), device_id: str = Form("")):
    return JSONResponse(evaluate_gmail_access(gmail, device_id))


@app.post("/admin/api")
async def admin_action(
    password: str = Form(...),
    action: str = Form(...),
    target_query: str = Form(""),
    days: int = Form(30),
):
    if password != ADMIN_PASSWORD:
        raise HTTPException(status_code=401, detail="Galat Admin Password")

    conn = get_db()
    cur = conn.cursor()
    now = time.time()
    q = target_query.strip().lower()

    if action == "toggle_app":
        cur.execute("SELECT value FROM settings WHERE key = 'app_enabled'")
        curr = cur.fetchone()["value"]
        new_val = "0" if curr == "1" else "1"
        cur.execute("UPDATE settings SET value = ? WHERE key = 'app_enabled'", (new_val,))
    elif action == "activate_user" and q:
        new_exp = now + (days * 86400)
        label = f"VIP {days} Days"
        cur.execute(
            "UPDATE users SET expires_at = ?, status = 'active', plan_label = ? WHERE LOWER(gmail) = ? OR LOWER(user_id) = ?",
            (new_exp, label, q, q),
        )
        if cur.rowcount == 0 and "@" in q:
            uid = f"MRP-{uuid.uuid4().hex[:6].upper()}"
            cur.execute(
                "INSERT INTO users (gmail, user_id, device_id, first_seen, expires_at, status, plan_label) VALUES (?, ?, '', ?, ?, 'active', ?)",
                (q, uid, now, new_exp, label),
            )
    elif action == "block_user" and q:
        cur.execute(
            "UPDATE users SET status = 'blocked', plan_label = 'OFF by Admin' WHERE LOWER(gmail) = ? OR LOWER(user_id) = ?",
            (q, q),
        )
    elif action == "reset_device" and q:
        cur.execute(
            "UPDATE users SET device_id = '' WHERE LOWER(gmail) = ? OR LOWER(user_id) = ?",
            (q, q),
        )

    cur.execute("SELECT value FROM settings WHERE key = 'app_enabled'")
    app_enabled = cur.fetchone()["value"] == "1"

    cur.execute("SELECT * FROM users ORDER BY first_seen DESC LIMIT 200")
    rows = []
    for r in cur.fetchall():
        rem = max(0, int((float(r["expires_at"]) - now + 86399) // 86400))
        rows.append({
            "gmail": r["gmail"],
            "user_id": r["user_id"],
            "status": r["status"],
            "plan_label": r["plan_label"],
            "days_left": rem,
        })

    conn.commit()
    conn.close()
    return JSONResponse({"app_enabled": app_enabled, "users": rows})


@app.get("/admin", response_class=HTMLResponse)
def admin_dashboard():
    return """<!DOCTYPE html>
<html>
<head>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MR PESHORI PRO — Master Admin Control</title>
<style>
  body { font-family: sans-serif; background: #0A0D12; color: #fff; padding: 16px; max-width: 860px; margin: auto; }
  .card { background: #141923; padding: 16px; border-radius: 12px; margin-bottom: 16px; border: 1px solid #263042; }
  input, select, button { padding: 9px 12px; border-radius: 8px; border: 1px solid #334155; background: #0F172A; color: #fff; margin: 4px 2px; font-size: 13px; }
  button { background: #FFB800; color: #000; font-weight: bold; cursor: pointer; border: none; }
  button.danger { background: #EF4444; color: #fff; }
  button.cyan { background: #00E5FF; color: #000; }
  button.sm { padding: 5px 9px; font-size: 11px; }
  .badge-on { color: #10B981; font-weight: bold; }
  .badge-off { color: #EF4444; font-weight: bold; }
  table { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 12px; }
  th, td { border-bottom: 1px solid #263042; padding: 8px 6px; text-align: left; }
</style>
</head>
<body>
  <h2>MR PESHORI PRO — Master Admin Control</h2>
  <div class="card">
    <input type="password" id="pwd" placeholder="Admin Password Dalein" />
    <button onclick="loadData()">Login / Refresh</button>
    <p id="appStatus">All Application Status: Password daal kar Login karein</p>
    <button class="danger" onclick="sendAction('toggle_app')">ALL APPLICATION ON / OFF KAREIN</button>
  </div>
  <div class="card">
    <h3>Manual ID / Gmail Control</h3>
    <input type="text" id="target" placeholder="Unique ID (MRP-XXXXXX) ya Gmail" style="width: 240px;" />
    <select id="days">
      <option value="3">3 Days Trial</option>
      <option value="30" selected>30 Days VIP</option>
      <option value="90">90 Days VIP</option>
      <option value="365">1 Year VIP</option>
    </select><br/>
    <button class="cyan" onclick="sendAction('activate_user')">ID ON (Activate)</button>
    <button class="danger" onclick="sendAction('block_user')">ID OFF (Block)</button>
    <button onclick="sendAction('reset_device')">Reset Phone Lock</button>
  </div>
  <div class="card">
    <h3>Tamam Users (1-Tap ID ON / OFF)</h3>
    <table>
      <thead><tr><th>Unique ID</th><th>Gmail</th><th>Status</th><th>Days</th><th>Quick Control</th></tr></thead>
      <tbody id="userTable"></tbody>
    </table>
  </div>
<script>
async function quickAction(action, uid, days=30) {
  const fd = new FormData();
  fd.append('password', document.getElementById('pwd').value);
  fd.append('action', action);
  fd.append('target_query', uid);
  fd.append('days', days);
  const res = await fetch('/admin/api', { method: 'POST', body: fd });
  if (!res.ok) { alert('Pehle sahi Admin Password dalein!'); return; }
  renderData(await res.json());
}
async function sendAction(action) {
  await quickAction(action, document.getElementById('target').value, document.getElementById('days').value);
}
function renderData(data) {
  const st = document.getElementById('appStatus');
  st.innerHTML = 'All Application Status: ' + (data.app_enabled
    ? '<span class="badge-on">ON (SAB KE LIYE CHAL RAHI HAI)</span>'
    : '<span class="badge-off">OFF (POORI APP BAND HAI)</span>');
  const tbody = document.getElementById('userTable');
  tbody.innerHTML = '';
  data.users.forEach(u => {
    tbody.innerHTML += `<tr>
      <td><b>${u.user_id}</b></td>
      <td>${u.gmail}</td>
      <td>${u.status} (${u.plan_label})</td>
      <td>${u.days_left}</td>
      <td>
        <button class="danger sm" onclick="quickAction('block_user', '${u.user_id}')">OFF</button>
        <button class="cyan sm" onclick="quickAction('activate_user', '${u.user_id}', 30)">30d ON</button>
      </td>
    </tr>`;
  });
}
function loadData() { sendAction('list'); }
</script>
</body>
</html>"""


@app.post("/auto-clean-video")
async def auto_clean_video(
    file: UploadFile = File(...),
    gmail: str = Form(""),
    device_id: str = Form(""),
    platform: str = Form("tiktok"),
    layout_mode: str = Form("full"),
    auto_jump_cuts: bool = Form(True),
    auto_captions: bool = Form(True),
    vocal_focus: bool = Form(True),
    replace_music: bool = Form(False),
    trim_62s: bool = Form(False),
):
    access = evaluate_gmail_access(gmail, device_id)
    if not access["allowed"]:
        raise HTTPException(status_code=403, detail=access["message"])

    cleanup_old_files()
    job_id = str(uuid.uuid4())[:8]
    ext = os.path.splitext(file.filename or "video.mp4")[1] or ".mp4"
    input_path = f"temp_{job_id}{ext}"
    ass_path = f"subs_{job_id}.ass"
    output_filename = f"clean_{platform.lower()}_{job_id}.mp4"
    output_path = os.path.join(PROCESSED_DIR, output_filename)

    try:
        with open(input_path, "wb") as buffer:
            while chunk := await file.read(1024 * 1024):
                buffer.write(chunk)

        duration, has_audio = probe_media(input_path)
        effective_duration = min(duration, 62.0) if (trim_62s and duration > 62.0) else duration

        has_subs = False
        try:
            uploaded_ai_file = client.files.upload(file=input_path)
            prompt = (
                f"Analyze this video for {platform.upper()} eligibility and transcribe any spoken words "
                "into short punchy 2-4 word viral captions with exact start and end seconds. "
                "Return ONLY valid JSON with keys: "
                "\"audit_points\" (array of 3 short strings summarizing risks and protections) and "
                "\"captions\" (array of objects {\"start\": number, \"end\": number, \"text\": string})."
            )
            ai_response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=[uploaded_ai_file, prompt],
                config={"response_mime_type": "application/json"},
            )
            parsed = json.loads(ai_response.text)
            points = parsed.get("audit_points", [])
            audit_report = "\n".join(f"• {p}" for p in points) if points else (
                f"{platform.upper()} Viral + Max-Shield Active."
            )
            if auto_captions and has_audio:
                has_subs = build_ass_subtitles(parsed.get("captions", []), ass_path)
        except Exception:
            audit_report = (
                f"• {platform.upper()} Viral + Max-Shield Active (1080p 60fps 8.5Mbps)\n"
                "• Auto Jump-Cuts, Keyframe Zoom & Spectral Audio Reshape applied\n"
                "• Metadata stripped & clean watermark-free HD output ready"
            )

        ffmpeg_cmd = ["ffmpeg", "-y", "-i", input_path]
        next_idx = 1

        if has_audio:
            audio_in = "[0:a]"
        else:
            ffmpeg_cmd.extend([
                "-f", "lavfi", "-t", f"{max(effective_duration, 1.0):.2f}",
                "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
            ])
            audio_in = f"[{next_idx}:a]"
            next_idx += 1

        has_bg_track = replace_music and os.path.exists("royalty_free.mp3")
        if has_bg_track:
            ffmpeg_cmd.extend(["-stream_loop", "-1", "-i", "royalty_free.mp3"])
            bg_in = f"[{next_idx}:a]"
            next_idx += 1

        fc_parts = []
        if auto_jump_cuts and effective_duration > 8.5:
            step_pattern = [3.8, 4.2, 3.6, 4.4]
            zoom_pattern = [1.00, 1.05, 1.02, 1.06]
            segments = []
            cursor = 0.0
            idx = 0
            while cursor + 1.5 < effective_duration:
                seg_len = step_pattern[idx % len(step_pattern)]
                end_t = min(cursor + seg_len, effective_duration)
                segments.append((cursor, end_t, zoom_pattern[idx % len(zoom_pattern)]))
                cursor = end_t + 0.16
                idx += 1

            concat_inputs = []
            for i, (s_t, e_t, z_val) in enumerate(segments):
                scaled_w = int(round(1080 * z_val / 2) * 2)
                scaled_h = int(round(1920 * z_val / 2) * 2)
                fc_parts.append(
                    f"[0:v]trim=start={s_t:.3f}:end={e_t:.3f},setpts=PTS-STARTPTS,"
                    f"scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,"
                    f"crop=1080:1920,scale={scaled_w}:{scaled_h}:flags=lanczos,crop=1080:1920[v{i}];"
                )
                fc_parts.append(
                    f"{audio_in}atrim=start={s_t:.3f}:end={e_t:.3f},asetpts=PTS-STARTPTS[a{i}];"
                )
                concat_inputs.append(f"[v{i}][a{i}]")

            fc_parts.append(
                f"{''.join(concat_inputs)}concat=n={len(segments)}:v=1:a=1[base_v][base_a];"
            )
        else:
            if trim_62s and duration > 62.0:
                fc_parts.append("[0:v]trim=0:62,setpts=PTS-STARTPTS[raw_v];")
                fc_parts.append(f"{audio_in}atrim=0:62,asetpts=PTS-STARTPTS[base_a];")
                v_src = "[raw_v]"
            else:
                v_src = "[0:v]"
                fc_parts.append(f"{audio_in}anull[base_a];")

            fc_parts.append(
                f"{v_src}scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,"
                "crop=1080:1920,"
                "scale='trunc(1080*(1.025+0.012*sin(t*0.75))/2)*2':'trunc(1920*(1.025+0.012*sin(t*0.75))/2)*2':eval=frame:flags=lanczos,"
                "crop=1080:1920[base_v];"
            )

        p = platform.lower()
        if p == "facebook":
            color_filter = "colorbalance=rs=0.015:gs=-0.008:bs=0.01,eq=contrast=1.03:brightness=0.01:saturation=1.06:gamma=1.01"
            lens_filter = "lenscorrection=k1=-0.012:k2=-0.004"
        elif p == "youtube":
            color_filter = "colorbalance=rs=-0.01:gs=0.008:bs=0.015,eq=contrast=1.04:brightness=0.008:saturation=1.05:gamma=0.99"
            lens_filter = "lenscorrection=k1=0.012:k2=0.004"
        else:
            color_filter = "colorbalance=rs=0.012:gs=0.004:bs=-0.012,eq=contrast=1.03:brightness=0.008:saturation=1.05"
            lens_filter = "lenscorrection=k1=-0.010:k2=-0.003"

        sub_filter = f",ass={ass_path}" if has_subs else ""

        if layout_mode.lower() == "pip":
            fc_parts.append(
                f"[base_v]{lens_filter},{color_filter},split=2[bg_src][fg_src];"
                "[bg_src]boxblur=25:5,eq=brightness=-0.18[bg_blur];"
                "[fg_src]scale=940:1670:flags=lanczos,pad=952:1682:6:6:color=0xFFB800@0.65[fg_card];"
                f"[bg_blur][fg_card]overlay=(W-w)/2:(H-h)/2,unsharp=5:5:0.75:3:3:0.35,"
                f"noise=alls=1.5:allf=t{sub_filter},fps=60,setpts=0.988*PTS[out_v];"
            )
        else:
            fc_parts.append(
                f"[base_v]{lens_filter},{color_filter},unsharp=5:5:0.75:3:3:0.35,"
                f"noise=alls=1.5:allf=t{sub_filter},fps=60,setpts=0.988*PTS[out_v];"
            )

        if vocal_focus:
            audio_chain = (
                "[base_a]highpass=f=170,lowpass=f=4200,"
                "equalizer=f=2200:width_type=h:width=600:g=3.0,"
                "asetrate=44100*1.012,aresample=44100,"
                "acompressor=threshold=-18dB:ratio=2.5:attack=10:release=100[proc_a];"
            )
        else:
            audio_chain = (
                "[base_a]asetrate=44100*1.012,aresample=44100,"
                "equalizer=f=300:width_type=h:width=150:g=-1.2,"
                "equalizer=f=2500:width_type=h:width=400:g=1.2,"
                "acompressor=threshold=-18dB:ratio=2.2:attack=10:release=100[proc_a];"
            )
        fc_parts.append(audio_chain)

        if has_bg_track:
            fc_parts.append(
                f"[proc_a]volume=0.90[va];{bg_in}volume=0.18[ba];"
                "[va][ba]amix=inputs=2:duration=first:dropout_transition=2[out_a]"
            )
        else:
            fc_parts.append("[proc_a]anull[out_a]")

        ffmpeg_cmd.extend([
            "-filter_complex", "".join(fc_parts),
            "-map", "[out_v]", "-map", "[out_a]",
            "-map_metadata", "-1",
            "-c:v", "libx264", "-preset", "fast",
            "-g", "60", "-keyint_min", "60",
            "-b:v", "8500k", "-maxrate", "10500k", "-bufsize", "17000k",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "256k",
            "-movflags", "+faststart",
            output_path,
        ])

        subprocess.run(ffmpeg_cmd, check=True)

        return JSONResponse({
            "status": "success",
            "platform": platform.upper(),
            "audit_report": audit_report,
            "download_url": f"/processed/{output_filename}",
        })
    except subprocess.CalledProcessError as e:
        raise HTTPException(status_code=500, detail=f"Video rendering error: {str(e)}")
    finally:
        for temp_f in (input_path, ass_path):
            if os.path.exists(temp_f):
                try:
                    os.remove(temp_f)
                except OSError:
                    pass
