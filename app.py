import os
import uuid
import shutil
import subprocess
from flask import Flask, render_template, request, send_from_directory, jsonify

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WORK_DIR = os.path.join(BASE_DIR, "work_clips")
os.makedirs(WORK_DIR, exist_ok=True)


def get_video_info(url):
    cmd = ["yt-dlp", "--no-playlist", "--dump-json", url]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or "Video info fetch nahi ho saki.")
    import json
    data = json.loads(res.stdout)
    return {
        "title": data.get("title", "Video"),
        "duration": data.get("duration") or 0,
    }


def cut_single_clip(url, start_sec, end_sec, out_path, aspect):
    # Direct range download via yt-dlp + ffmpeg trim & aspect ratio
    section_spec = f"*{start_sec}-{end_sec}"
    raw_file = out_path + "_raw.mp4"

    dl_cmd = [
        "yt-dlp",
        "--no-playlist",
        "--download-sections", section_spec,
        "--force-keyframes-at-cuts",
        "-f", "bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720][ext=mp4]/bv*[height<=720]+ba/b",
        "--merge-output-format", "mp4",
        "-o", raw_file,
        url
    ]

    dl_res = subprocess.run(dl_cmd, capture_output=True, text=True, timeout=180)
    if dl_res.returncode != 0 or not os.path.exists(raw_file):
        raise RuntimeError(dl_res.stderr.strip() or "Clip segment download nahi ho saka.")

    exact_dur = max(1, end_sec - start_sec)

    if aspect == "9:16":
        # Center crop to 9:16 vertical (720x1280)
        vf_filter = "crop=ih*(9/16):ih,scale=720:1280:force_original_aspect_ratio=disable"
    else:
        # Keep 16:9 / original scaled cleanly up to 1280px wide
        vf_filter = "scale=1280:-2:force_original_aspect_ratio=decrease"

    ff_cmd = [
        "ffmpeg", "-y",
        "-i", raw_file,
        "-t", str(exact_dur),
        "-vf", vf_filter,
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-crf", "26",
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        out_path
    ]

    ff_res = subprocess.run(ff_cmd, capture_output=True, text=True, timeout=180)
    if os.path.exists(raw_file):
        os.remove(raw_file)

    if ff_res.returncode != 0 or not os.path.exists(out_path):
        raise RuntimeError(ff_res.stderr.strip() or "FFmpeg clip export fail ho gaya.")


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/info", methods=["POST"])
def api_info():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url:
        return jsonify({"error": "Pehle video ya stream ka link daalein."}), 400
    try:
        info = get_video_info(url)
        return jsonify(info)
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/batch", methods=["POST"])
def api_batch():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    clip_dur = max(5, min(180, int(data.get("duration") or 30)))
    start_clip = max(1, int(data.get("start_clip") or 1))
    batch_size = max(1, min(10, int(data.get("batch_size") or 10)))
    aspect = data.get("aspect") if data.get("aspect") in ("16:9", "9:16") else "16:9"

    if not url:
        return jsonify({"error": "Link zaroori hai."}), 400

    job_id = str(uuid.uuid4())[:8]
    job_dir = os.path.join(WORK_DIR, job_id)
    os.makedirs(job_dir, exist_ok=True)

    clips_result = []
    try:
        for i in range(batch_size):
            clip_num = start_clip + i
            t_start = (clip_num - 1) * clip_dur
            t_end = clip_num * clip_dur
            filename = f"clip_{clip_num}_{aspect.replace(':', 'x')}.mp4"
            out_path = os.path.join(job_dir, filename)

            cut_single_clip(url, t_start, t_end, out_path, aspect)
            clips_result.append({
                "clip_num": clip_num,
                "start": t_start,
                "end": t_end,
                "download_url": f"/download/{job_id}/{filename}",
                "filename": filename
            })

        return jsonify({
            "job_id": job_id,
            "next_start_clip": start_clip + batch_size,
            "clips": clips_result
        })
    except Exception as e:
        shutil.rmtree(job_dir, ignore_errors=True)
        return jsonify({"error": str(e)}), 500


@app.route("/download/<job_id>/<filename>")
def download_file(job_id, filename):
    safe_job = os.path.basename(job_id)
    safe_name = os.path.basename(filename)
    directory = os.path.join(WORK_DIR, safe_job)
    if not os.path.exists(os.path.join(directory, safe_name)):
        return "File expire ho chuki ya maujood nahi hai.", 404
    return send_from_directory(directory, safe_name, as_attachment=True)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)