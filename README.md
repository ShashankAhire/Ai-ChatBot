# Shanks Bot

Shanks Bot is a small, general-purpose chat app created by **Shashank Ahire, Cloud Platform Engineer**. It provides a familiar chat interface for trying a language model hosted on your own server. The app uses React + Vite, FastAPI, Ollama, and the official OpenAI Python SDK.

Created by [Shashank Ahire](https://www.linkedin.com/in/shashank-ahire-a5841b20b) · Cloud Platform Engineer

## Deploy to AWS EC2 with one command

The deploy script builds the frontend on your computer, launches an Amazon Linux 2023 EC2 instance, installs the selected Ollama model and backend, and configures Apache to serve the app. It does not install Node.js on EC2.

### 1. Install local tools

Install **Python 3.9+**, **Node.js 22+**, **npm**, and the system **OpenSSH client** (`ssh` and `scp`). Install the AWS CLI if you want to configure credentials with `aws configure`.

Clone the repository and open a terminal in its folder:

```bash
git clone https://github.com/YOUR_GITHUB_NAME/shanks-bot.git
cd shanks-bot
python -m pip install -r deploy/requirements.txt
```

### 2. Configure AWS credentials locally

Use the AWS CLI credential chain. For example, run `aws configure` and enter your access key, secret key, and default region when prompted. Alternatively, set `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, and `AWS_DEFAULT_REGION` in your terminal environment.

**Never paste AWS credentials into this repository, `deploy/config.json`, or a command committed to shell history.** The script uses your local AWS credential chain and does not copy AWS keys to EC2.

The AWS managed **AmazonEC2FullAccess** policy works without an additional SSM permission. The script first looks up the Amazon Linux AMI through SSM, then falls back to EC2 `DescribeImages` if SSM access is denied. For a custom least-privilege policy, allow the required EC2 actions and either SSM `GetParameter` or EC2 `DescribeImages`, plus the other AWS operations used by deployment.

### 3. Deploy

From the repository root, run:

```bash
python deploy.py --model qwen2.5:0.5b --name my-chatbot
```

The default instance is a `t3.medium`; the script uses the latest Amazon Linux 2023 x86_64 AMI and a 20 GB `gp3` root volume. It prints the chat URL and SSH command when setup is complete. The first deployment can take several minutes while AWS starts the instance and Ollama downloads the model.

You can also copy `deploy/config.example.json` to `deploy/config.json` and edit the model, instance name/type, region, bot name, prompt, or SSH CIDR. `deploy/config.json` is gitignored. CLI flags override values in the config file:

```bash
python deploy.py --model qwen2.5:0.5b --name my-chatbot --instance-type t3.medium --region us-east-1
```

To limit SSH access, set `ssh_cidr` in the config file or use `--ssh-cidr YOUR_PUBLIC_IP/32` (for example `198.51.100.8/32`).

### 4. Remove AWS resources when finished

The saved deployment state lets the script remove the instance, security group, and key pair it created:

```bash
python deploy.py --destroy
```

Review the resources and type `yes` to confirm. To skip the prompt:

```bash
python deploy.py --destroy --yes
```

## Security and cost notes

For easy class/demo access, the default security group opens **SSH (22) to `0.0.0.0/0`** and **HTTP (80) to `0.0.0.0/0`**. Restrict SSH with `--ssh-cidr` whenever possible. The demo uses HTTP and has no login, so do not use it for private conversations or expose it broadly. The EC2 instance and storage incur AWS charges while they exist; run `python deploy.py --destroy` when finished. AWS credentials remain on your computer.

## Run locally

Install [Ollama](https://ollama.com/download) and download a model:

```bash
ollama pull qwen2.5:0.5b
```

In one terminal, create a virtual environment from the repository root and start FastAPI:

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

In a second terminal, run the Vite frontend (Node.js 22+):

```bash
cd frontend
npm ci --include=optional
npm run dev
```

Open the local URL shown by Vite. The development server forwards `/api` requests to FastAPI. The browser keeps chat history only for the current page; refreshing or starting a new chat clears it.

## Troubleshooting

- If deployment reports missing AWS credentials, run `aws configure` or set the standard AWS environment variables in the same terminal.
- If Apache returns `503` while `curl http://127.0.0.1:8000/api/health` works and SELinux is `Enforcing`, allow Apache to connect to the backend with `sudo setsebool -P httpd_can_network_connect 1`.
- Building `frontend/` requires Node.js 22 or newer; Vite 8 does not run on Node.js 18.
- If SSH cannot read the generated key on Windows, the script uses `icacls` to disable inheritance and grant the current user read access. The key and deployment state are stored under the gitignored `.deploy/` folder.

## Tests

Backend tests (run from `backend/`):

```bash
python -m unittest discover -s tests -v
```
