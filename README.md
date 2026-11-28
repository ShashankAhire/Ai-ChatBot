# Shanks Bot

Shanks Bot is a personal chatbot created by **Shashank Ahire, Cloud Platform Engineer**. It provides a familiar, general-purpose chat interface for trying a language model hosted on his own server. The React + Vite frontend connects to a FastAPI backend, which uses the official OpenAI Python SDK to call Qwen 2.5 0.5B through Ollama's local OpenAI-compatible API.

## Run locally

### 1. Install and start the model

Install [Ollama](https://ollama.com/download), then download the model:

```bash
ollama pull qwen2.5:0.5b
```

Ollama normally starts its local service automatically. If it is not running, start it in a separate terminal:

```bash
ollama serve
```

### 2. Start the API

Use Python 3.9 or newer. From the project root, create and activate a virtual environment, then install the backend packages.

Windows PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
uvicorn main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
```

Linux or macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
uvicorn main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
```

Check `http://127.0.0.1:8000/api/health` for the API status.

### 3. Start the frontend

Use Node.js 22 or newer. In a second terminal:

```bash
cd frontend
npm ci
npm run dev
```

Open the local URL shown by Vite. The Vite development server proxies `/api` requests to FastAPI.

## How chat memory works

The browser keeps the messages in page memory and sends the conversation with each request. New chat or a page refresh clears it; nothing is saved to disk. The backend includes at most the latest eight messages and 2,000 characters in a model request, which keeps the prompt modest for the EC2 instance.

## Deploy to Amazon Linux 2023 on EC2

The deployment below assumes an x86-64 Amazon Linux 2023 `t3.medium` and Apache `httpd`. Ollama hosts the model locally; Apache serves the built frontend and forwards `/api` to FastAPI.

### 1. Install the server packages and model

Connect to the instance over SSH. Install the required packages and Ollama:

```bash
sudo dnf update -y
sudo dnf install -y httpd python3 python3-pip zstd
curl -fsSL https://ollama.com/install.sh | sh
sudo systemctl enable --now ollama
ollama pull qwen2.5:0.5b
```

The Ollama service should listen on localhost at port `11434`. Do not open that port in the EC2 security group.

### 2. Build and upload the app

On your computer, build the frontend and create a remote upload directory:

```bash
cd frontend
npm ci
npm run build
cd ..
ssh -i path/to/your-key.pem ec2-user@EC2_PUBLIC_IP "mkdir -p ~/chatbot-upload"
scp -i path/to/your-key.pem -r frontend/dist ec2-user@EC2_PUBLIC_IP:~/chatbot-upload/chatbot-dist
scp -i path/to/your-key.pem -r backend deploy ec2-user@EC2_PUBLIC_IP:~/chatbot-upload/
```

Replace `EC2_PUBLIC_IP` with the instance's public IPv4 address. On EC2, install the backend and copy the frontend files:

On Windows PowerShell, if OpenSSH reports that the PEM key has bad permissions, remove inherited/group access and grant read access to your account:

```powershell
$keyPath = ".\your-key.pem"
icacls $keyPath /inheritance:r
icacls $keyPath /remove "BUILTIN\Users" "NT AUTHORITY\Authenticated Users" "Everyone"
icacls $keyPath /grant:r "$($env:USERNAME):(R)"
```

```bash
sudo mkdir -p /opt/chatbot/backend /var/www/chatbot
sudo cp -r ~/chatbot-upload/backend/. /opt/chatbot/backend/
sudo chown -R ec2-user:ec2-user /opt/chatbot/backend
python3 -m venv /opt/chatbot/backend/.venv
/opt/chatbot/backend/.venv/bin/pip install -r /opt/chatbot/backend/requirements.txt
sudo cp -r ~/chatbot-upload/chatbot-dist/. /var/www/chatbot/
sudo chmod -R a+rX /var/www/chatbot
```

### 3. Configure the services

Copy the included systemd and Apache configuration files, then start the services:

```bash
sudo cp ~/chatbot-upload/deploy/chatbot-api.service /etc/systemd/system/
sudo cp ~/chatbot-upload/deploy/httpd-chatbot.conf /etc/httpd/conf.d/chatbot.conf
sudo httpd -t
sudo systemctl daemon-reload
sudo systemctl enable --now chatbot-api httpd
```

Confirm that `ollama` is also running:

```bash
sudo systemctl status ollama chatbot-api httpd
```

Open `http://EC2_PUBLIC_IP` in a browser. In the EC2 security group, allow SSH only from your IP and allow HTTP port 80 only from the IP ranges that should use the demo. Do not open ports 8000 or 11434.

This learning deployment uses plain HTTP and has no login. Do not use it for private conversations or expose it broadly; add HTTPS and authentication before any wider use. A `t3.medium` can run this small quantized model on CPU for low-concurrency learning, but responses may be slow and sustained CPU usage can consume burst credits.

### Useful service checks

```bash
sudo journalctl -u chatbot-api -f
sudo journalctl -u ollama -f
curl http://127.0.0.1:8000/api/health
```

## Troubleshooting

- If SELinux is `Enforcing` and Apache returns `503` while `curl http://127.0.0.1:8000/api/health` works, allow Apache to connect to the backend: `sudo setsebool -P httpd_can_network_connect 1`.
- Building `frontend/` requires Node.js 22 or newer. Vite 8 does not run on Node.js 18.

## Run the focused backend test

With the backend requirements installed and the virtual environment activated:

```bash
cd backend
python -m unittest discover -s tests
```
