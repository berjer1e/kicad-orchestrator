"""Remote bootstrapper executed on a Google Colab GPU VM via `colab exec`."""

import os
import re
import subprocess
import time

MODEL_NAME = os.environ.get(
    "QWEN_MODEL_NAME",
    "hf.co/nokeepai/Qwen4-35B-A3B-Unbound-GGUF:Q4_K_M",
)

print("=== 1. Checking GPU ===", flush=True)
subprocess.run(
    ["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv"],
    check=False,
)

print("=== 2. Installing zstd, pciutils, Ollama, cloudflared ===", flush=True)
subprocess.run(
    [
        "bash",
        "-lc",
        "apt-get update -qq && apt-get install -y -qq zstd pciutils && "
        "curl -fsSL https://ollama.com/install.sh | sh && "
        "wget -q https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 "
        "-O /usr/local/bin/cloudflared && chmod +x /usr/local/bin/cloudflared",
    ],
    check=True,
)

print("=== 3. Starting Ollama server (32K context) ===", flush=True)
subprocess.run(["pkill", "-f", "ollama serve"], stderr=subprocess.DEVNULL)
subprocess.run(["pkill", "-f", "cloudflared"], stderr=subprocess.DEVNULL)
time.sleep(1)

env = os.environ.copy()
env["OLLAMA_HOST"] = "127.0.0.1:11434"
env["OLLAMA_ORIGINS"] = "*"
env["OLLAMA_CONTEXT_LENGTH"] = "32768"
env["OLLAMA_FLASH_ATTENTION"] = "1"
subprocess.Popen(
    ["ollama", "serve"],
    env=env,
    stdout=open("/tmp/ollama.log", "w"),
    stderr=subprocess.STDOUT,
)
time.sleep(3)

print(f"=== 4. Pulling {MODEL_NAME} ===", flush=True)
subprocess.run(["ollama", "pull", MODEL_NAME], check=True)

print("=== 5. Starting Cloudflare tunnel ===", flush=True)
cf_log = "/tmp/cloudflared.log"
subprocess.Popen(
    [
        "cloudflared",
        "tunnel",
        "--url",
        "http://127.0.0.1:11434",
        "--http-host-header",
        "localhost:11434",
        "--no-autoupdate",
    ],
    stdout=open(cf_log, "w"),
    stderr=subprocess.STDOUT,
)

public_url = None
for _ in range(30):
    time.sleep(1)
    txt = open(cf_log, errors="ignore").read()
    m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", txt)
    if m:
        public_url = m.group(0)
        break

if not public_url:
    print("ERROR: Failed to obtain trycloudflare URL.", flush=True)
    print(open(cf_log, errors="ignore").read()[-1500:], flush=True)
    raise SystemExit(1)

print(f"\nOPENCODE_BASE_URL={public_url}/v1", flush=True)
print(f"OPENCODE_MODEL_ID={MODEL_NAME}", flush=True)
print("READY! Keep this window open while using OpenCode.", flush=True)
