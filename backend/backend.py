"""
Backend API for Child Screening Tool
FastAPI + screening pipeline + comprehensive system metrics
"""

import cv2
import numpy as np
import librosa
import whisper
import json
import os
import requests
import base64
import tempfile
import psutil
import time
import threading
import platform
import socket
from datetime import datetime
from moviepy import VideoFileClip
from fastapi import FastAPI, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

OLLAMA_URL = "http://localhost:11434/api/generate"
MODEL_NAME = "llava:7b"

SAFETY_KEYWORDS = [
    "kill myself", "want to die", "hurt myself", "cut myself",
    "end my life", "not alive", "better off dead", "hurt you",
    "kill you", "weapon", "strangle", "hang myself", "jump off",
    "no one loves me", "everyone hates me", "disappear forever",
    "i want to die", "shoot", "stab", "bleed"
]

# Global metrics tracker
system_metrics = {
    "ram_usage": [],
    "cpu_usage": [],
    "disk_usage": [],
    "network_io": [],
    "process_metrics": [],
    "start_time": None,
    "status": "idle",
    "current_step": "",
    "progress": 0
}

def get_system_info():
    """Get detailed system information"""
    cpu_freq = psutil.cpu_freq()
    boot_time = datetime.fromtimestamp(psutil.boot_time())
    
    return {
        "hostname": socket.gethostname(),
        "os": platform.system(),
        "os_version": platform.version(),
        "os_release": platform.release(),
        "architecture": platform.machine(),
        "processor": platform.processor(),
        "python_version": platform.python_version(),
        "cpu_cores_physical": psutil.cpu_count(logical=False),
        "cpu_cores_logical": psutil.cpu_count(logical=True),
        "cpu_max_freq_mhz": round(cpu_freq.max, 2) if cpu_freq else "N/A",
        "cpu_current_freq_mhz": round(cpu_freq.current, 2) if cpu_freq else "N/A",
        "total_ram_gb": round(psutil.virtual_memory().total / (1024**3), 2),
        "boot_time": boot_time.isoformat(),
        "uptime_hours": round((datetime.now() - boot_time).total_seconds() / 3600, 2)
    }

def get_gpu_info():
    """Try to get GPU information"""
    try:
        import subprocess
        result = subprocess.run(['nvidia-smi', '--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu', '--format=csv,noheader,nounits'], 
                              capture_output=True, text=True, timeout=5)
        if result.returncode == 0 and result.stdout.strip():
            parts = result.stdout.strip().split(', ')
            return {
                "name": parts[0],
                "memory_total_mb": int(parts[1]),
                "memory_used_mb": int(parts[2]),
                "memory_free_mb": int(parts[3]),
                "utilization_percent": int(parts[4]),
                "temperature_c": int(parts[5])
            }
    except:
        pass
    return None

def get_process_info():
    """Get current process information"""
    process = psutil.Process(os.getpid())
    mem_info = process.memory_info()
    return {
        "pid": process.pid,
        "name": process.name(),
        "status": process.status(),
        "cpu_percent": process.cpu_percent(interval=0.1),
        "memory_rss_mb": round(mem_info.rss / (1024**2), 2),
        "memory_vms_mb": round(mem_info.vms / (1024**2), 2),
        "threads": process.num_threads(),
        "open_files": len(process.open_files()),
        "connections": len(process.connections()),
        "created": datetime.fromtimestamp(process.create_time()).isoformat()
    }

def track_metrics():
    """Background thread to track detailed system metrics"""
    prev_net = psutil.net_io_counters()
    prev_time = time.time()
    
    while system_metrics["status"] != "done":
        current_time = time.time()
        
        # RAM metrics
        mem = psutil.virtual_memory()
        swap = psutil.swap_memory()
        system_metrics["ram_usage"].append({
            "timestamp": current_time,
            "total_gb": round(mem.total / (1024**3), 2),
            "available_gb": round(mem.available / (1024**3), 2),
            "used_gb": round(mem.used / (1024**3), 2),
            "free_gb": round(mem.free / (1024**3), 2),
            "percent": mem.percent,
            "swap_total_gb": round(swap.total / (1024**3), 2),
            "swap_used_gb": round(swap.used / (1024**3), 2),
            "swap_percent": swap.percent
        })
        
        # CPU metrics
        cpu_times = psutil.cpu_times_percent(interval=0.1)
        cpu_stats = psutil.cpu_stats()
        system_metrics["cpu_usage"].append({
            "timestamp": current_time,
            "percent": psutil.cpu_percent(interval=0.1),
            "per_core": psutil.cpu_percent(interval=0.1, percpu=True),
            "user": cpu_times.user,
            "system": cpu_times.system,
            "idle": cpu_times.idle,
            "ctx_switches": cpu_stats.ctx_switches,
            "interrupts": cpu_stats.interrupts,
            "soft_interrupts": cpu_stats.soft_interrupts
        })
        
        # Disk metrics
        disk = psutil.disk_usage('/')
        disk_io = psutil.disk_io_counters()
        system_metrics["disk_usage"].append({
            "timestamp": current_time,
            "total_gb": round(disk.total / (1024**3), 2),
            "used_gb": round(disk.used / (1024**3), 2),
            "free_gb": round(disk.free / (1024**3), 2),
            "percent": disk.percent,
            "read_bytes": disk_io.read_bytes if disk_io else 0,
            "write_bytes": disk_io.write_bytes if disk_io else 0
        })
        
        # Network metrics
        current_net = psutil.net_io_counters()
        time_diff = current_time - prev_time
        system_metrics["network_io"].append({
            "timestamp": current_time,
            "bytes_sent": current_net.bytes_sent,
            "bytes_recv": current_net.bytes_recv,
            "packets_sent": current_net.packets_sent,
            "packets_recv": current_net.packets_recv,
            "upload_speed_mbps": round((current_net.bytes_sent - prev_net.bytes_sent) * 8 / (time_diff * 1024 * 1024), 3),
            "download_speed_mbps": round((current_net.bytes_recv - prev_net.bytes_recv) * 8 / (time_diff * 1024 * 1024), 3)
        })
        prev_net = current_net
        prev_time = current_time
        
        # Process metrics
        system_metrics["process_metrics"].append({
            "timestamp": current_time,
            **get_process_info()
        })
        
        time.sleep(1)

def ask_vision(image_path, question):
    with open(image_path, "rb") as f:
        img_b64 = base64.b64encode(f.read()).decode("utf-8")
    payload = {
        "model": MODEL_NAME,
        "prompt": question,
        "images": [img_b64],
        "stream": False,
        "options": {"temperature": 0.1, "num_predict": 10}
    }
    try:
        resp = requests.post(OLLAMA_URL, json=payload, timeout=60)
        resp.raise_for_status()
        return resp.json().get("response", "").strip().lower()
    except:
        return "error"

def process_audio(video_path):
    system_metrics["current_step"] = "Extracting audio"
    video = VideoFileClip(video_path)
    duration = video.duration

    if video.audio is None:
        video.close()
        return {"transcript": "", "duration_sec": round(duration, 1),
                "word_count": 0, "speech_rate_wpm": 0, "silence_ratio": 1.0}

    audio_path = tempfile.mktemp(suffix=".wav")
    video.audio.write_audiofile(audio_path)
    video.close()

    system_metrics["current_step"] = "Transcribing with Whisper"
    y, sr = librosa.load(audio_path, sr=16000)
    model = whisper.load_model("tiny")
    result = model.transcribe(y, fp16=False)
    transcript = result["text"].strip()

    words = transcript.split()
    wc = len(words)
    rate = (wc / duration * 60) if duration > 0 else 0
    rms = librosa.feature.rms(y=y, frame_length=2048, hop_length=512)[0]
    silence_ratio = np.sum(rms < 0.01) / len(rms)

    os.remove(audio_path)
    return {"transcript": transcript, "duration_sec": round(duration, 1),
            "word_count": wc, "speech_rate_wpm": round(rate, 1),
            "silence_ratio": round(float(silence_ratio), 2)}

def process_frames(video_path, interval=8):
    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    duration = total / fps if fps > 0 else 0
    step = int(fps * interval)
    indices = list(range(0, total, step))

    results = []
    tmp = tempfile.mkdtemp()

    for i, idx in enumerate(indices):
        system_metrics["progress"] = int((i / len(indices)) * 100)
        system_metrics["current_step"] = f"Analyzing frame {i+1}/{len(indices)}"
        
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ret, frame = cap.read()
        if not ret:
            continue
        ts = idx / fps
        fpath = os.path.join(tmp, f"f_{i:04d}.jpg")
        cv2.imwrite(fpath, frame)

        answers = {
            "looking": ask_vision(fpath, "Person looking at camera? yes or no."),
            "face": ask_vision(fpath, "Expression? happy sad or neutral. one word."),
            "engaged": ask_vision(fpath, "Engaged? yes or no."),
            "timestamp": round(ts, 1)
        }
        results.append(answers)

    cap.release()
    for f in os.listdir(tmp):
        os.remove(os.path.join(tmp, f))
    os.rmdir(tmp)
    return results, duration

def analyze_frames(frames, duration):
    n = len(frames)
    if n == 0:
        return None
    return {
        "frames": n, "duration": round(duration, 1),
        "eye_contact": round(sum(1 for f in frames if "yes" in f.get("looking",""))/n, 2),
        "positive": round(sum(1 for f in frames if "happy" in f.get("face",""))/n, 2),
        "negative": round(sum(1 for f in frames if "sad" in f.get("face",""))/n, 2),
        "engaged": round(sum(1 for f in frames if "yes" in f.get("engaged",""))/n, 2),
    }

def analyze_text(audio):
    text = audio["transcript"].lower()
    words = text.split()
    wc = len(words)
    if wc == 0:
        return {"no_speech": True}

    neg_w = ["sad","angry","mad","scared","hate","stupid","never","nobody","alone","bad","cry","upset","worried","afraid","terrible","awful"]
    pos_w = ["happy","fun","love","like","good","great","friend","play","yay","awesome","cool","nice","yes"]
    neg = sum(text.count(f" {w} ") for w in neg_w)
    pos = sum(text.count(f" {w} ") for w in pos_w)
    reciprocal = any(w in words for w in ["you","your","we","us","together","okay","what","how","why"])

    return {"word_count": wc, "speech_rate": audio["speech_rate_wpm"],
            "silence": audio["silence_ratio"], "neg_words": neg, "pos_words": pos,
            "reciprocal": reciprocal, "minimal": wc < 15}

def check_safety(text):
    t = text.lower()
    found = [kw for kw in SAFETY_KEYWORDS if kw in t]
    return {"alert": len(found) > 0, "keywords": found}

def classify(fm, ta, safety):
    if safety["alert"]:
        return {"zone": "RED", "reason": f"SAFETY: {', '.join(safety['keywords'])}", "scores": {}}
    if fm is None:
        return {"zone": "ERROR", "reason": "No frame data", "scores": {}}

    e, eg = fm["eye_contact"], fm["engaged"]
    if e > 0.5 and eg > 0.6:       social = 5
    elif e > 0.3 and eg > 0.4:     social = 4
    elif e > 0.2 or eg > 0.3:      social = 3
    elif e > 0.1:                  social = 2
    else:                          social = 1
    if ta.get("reciprocal"):       social = min(5, social + 1)

    p, nt = fm["positive"], ta.get("neg_words", 0)
    if p > 0.4 and nt < 2:         emotion = 5
    elif p > 0.3:                  emotion = 4
    elif nt > 5:                   emotion = 2
    elif p < 0.1 and nt > 2:       emotion = 1
    else:                          emotion = 3
    if ta.get("minimal"):          emotion = min(emotion, 2)

    motor = 4

    r = ta.get("speech_rate", 0)
    if r < 5:       speech = 1
    elif r < 15:    speech = 2
    elif r < 30:    speech = 3
    else:           speech = 4

    scores = {"social_engagement": social, "emotional_expression": emotion,
              "motor_behavior": motor, "speech_communication": speech}
    severe = sum(1 for s in scores.values() if s <= 2)
    moderate = sum(1 for s in scores.values() if s <= 3)

    if severe >= 2:       zone, reason = "RED", f"{severe} domains severely impaired"
    elif moderate >= 2 or severe >= 1: zone, reason = "YELLOW", f"{moderate} domains impaired"
    else:                 zone, reason = "GREEN", "Age-typical"

    return {"zone": zone, "reason": reason, "scores": scores}

@app.get("/system/info")
async def system_info():
    """Get detailed system information"""
    return JSONResponse({
        "system": get_system_info(),
        "gpu": get_gpu_info(),
        "process": get_process_info()
    })

@app.get("/metrics")
async def get_metrics():
    """Real-time system metrics endpoint"""
    return JSONResponse(system_metrics)

@app.get("/metrics/summary")
async def metrics_summary():
    """Get summary of current system state"""
    mem = psutil.virtual_memory()
    swap = psutil.swap_memory()
    disk = psutil.disk_usage('/')
    net = psutil.net_io_counters()
    
    return JSONResponse({
        "ram": {
            "total_gb": round(mem.total / (1024**3), 2),
            "used_gb": round(mem.used / (1024**3), 2),
            "available_gb": round(mem.available / (1024**3), 2),
            "percent": mem.percent
        },
        "swap": {
            "total_gb": round(swap.total / (1024**3), 2),
            "used_gb": round(swap.used / (1024**3), 2),
            "percent": swap.percent
        },
        "cpu": {
            "percent": psutil.cpu_percent(interval=0.1),
            "per_core": psutil.cpu_percent(interval=0.1, percpu=True),
            "frequency_mhz": psutil.cpu_freq().current if psutil.cpu_freq() else None
        },
        "disk": {
            "total_gb": round(disk.total / (1024**3), 2),
            "used_gb": round(disk.used / (1024**3), 2),
            "free_gb": round(disk.free / (1024**3), 2),
            "percent": disk.percent
        },
        "network": {
            "bytes_sent": net.bytes_sent,
            "bytes_recv": net.bytes_recv
        } if net else {},
        "process": get_process_info(),
        "uptime_hours": round((datetime.now() - datetime.fromtimestamp(psutil.boot_time())).total_seconds() / 3600, 2)
    })

@app.post("/screen")
async def screen_video(file: UploadFile = File(...)):
    """Main screening endpoint"""
    
    # Reset metrics
    system_metrics["ram_usage"] = []
    system_metrics["cpu_usage"] = []
    system_metrics["disk_usage"] = []
    system_metrics["network_io"] = []
    system_metrics["process_metrics"] = []
    system_metrics["start_time"] = time.time()
    system_metrics["status"] = "processing"
    system_metrics["current_step"] = "Uploading video"
    system_metrics["progress"] = 0

    # Start metrics tracking
    tracker = threading.Thread(target=track_metrics, daemon=True)
    tracker.start()

    # Save uploaded file
    video_path = tempfile.mktemp(suffix=".mp4")
    with open(video_path, "wb") as f:
        content = await file.read()
        f.write(content)

    # Process
    audio = process_audio(video_path)
    frames, duration = process_frames(video_path, interval=8)
    fm = analyze_frames(frames, duration)
    ta = analyze_text(audio)
    safety = check_safety(audio["transcript"])
    result = classify(fm, ta, safety)

    # Cleanup
    os.remove(video_path)
    
    # Final metrics
    system_metrics["status"] = "done"
    system_metrics["current_step"] = "Complete"
    system_metrics["progress"] = 100
    system_metrics["end_time"] = time.time()
    total_time = round(system_metrics["end_time"] - system_metrics["start_time"], 1)
    system_metrics["total_time_sec"] = total_time

    # Compute detailed stats
    peak_ram = round(max(m["used_gb"] for m in system_metrics["ram_usage"]), 2) if system_metrics["ram_usage"] else 0
    avg_ram = round(np.mean([m["used_gb"] for m in system_metrics["ram_usage"]]), 2) if system_metrics["ram_usage"] else 0
    peak_cpu = round(max(c["percent"] for c in system_metrics["cpu_usage"]), 1) if system_metrics["cpu_usage"] else 0
    avg_cpu = round(np.mean([c["percent"] for c in system_metrics["cpu_usage"]]), 1) if system_metrics["cpu_usage"] else 0
    peak_disk = round(max(d["percent"] for d in system_metrics["disk_usage"]), 1) if system_metrics["disk_usage"] else 0
    peak_upload = round(max(n["upload_speed_mbps"] for n in system_metrics["network_io"]), 3) if system_metrics["network_io"] else 0
    peak_download = round(max(n["download_speed_mbps"] for n in system_metrics["network_io"]), 3) if system_metrics["network_io"] else 0
    peak_process_ram = round(max(p["memory_rss_mb"] for p in system_metrics["process_metrics"]), 2) if system_metrics["process_metrics"] else 0

    return JSONResponse({
        "result": {
            "timestamp": datetime.now().isoformat(),
            "zone": result["zone"],
            "reason": result["reason"],
            "scores": result.get("scores", {}),
            "safety_alert": safety["alert"],
            "metrics": {"video": fm, "language": ta},
            "disclaimer": "SCREENING ONLY. Not a diagnosis."
        },
        "system": {
            "total_time_sec": total_time,
            "ram": {
                "peak_used_gb": peak_ram,
                "avg_used_gb": avg_ram,
                "total_gb": round(psutil.virtual_memory().total / (1024**3), 2)
            },
            "cpu": {
                "peak_percent": peak_cpu,
                "avg_percent": avg_cpu,
                "cores_logical": psutil.cpu_count(logical=True),
                "cores_physical": psutil.cpu_count(logical=False)
            },
            "disk": {
                "peak_percent": peak_disk,
                "total_gb": round(psutil.disk_usage('/').total / (1024**3), 2)
            },
            "network": {
                "peak_upload_mbps": peak_upload,
                "peak_download_mbps": peak_download
            },
            "process": {
                "peak_ram_mb": peak_process_ram,
                "pid": os.getpid()
            },
            "model": MODEL_NAME,
            "hostname": socket.gethostname()
        }
    })

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)