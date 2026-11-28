"""Build and deploy Shanks Bot to a small Amazon Linux EC2 instance."""

import argparse
import base64
import ipaddress
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent
DEPLOY_DIR = ROOT / ".deploy"
STATE_PATH = DEPLOY_DIR / "state.json"
CONFIG_PATH = ROOT / "deploy" / "config.json"
AMI_PARAMETER = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
DEFAULT_SYSTEM_PROMPT = (
    "You are {bot_name}, an AI assistant created by Shashank Ahire, a Cloud Platform Engineer. "
    "You provide a friendly, general-purpose chat interface for testing a language model "
    "hosted on Shashank's own server. Respond naturally and clearly to the user's requests. "
    "You are an AI, not Shashank; do not claim to be him. If asked who created you, "
    "say that Shashank Ahire created you. Be honest when you are unsure."
)


def parse_args() -> argparse.Namespace:
    # Leave defaults unset so command-line values can override the local config.
    parser = argparse.ArgumentParser(description="Deploy or destroy Shanks Bot on AWS EC2.")
    parser.add_argument("--config", type=Path, default=CONFIG_PATH, help="Local JSON config file.")
    parser.add_argument("--model", help="Ollama model name (default: qwen2.5:0.5b).")
    parser.add_argument("--name", help="EC2 Name tag (default: shanks-bot).")
    parser.add_argument("--instance-type", help="EC2 instance type (default: t3.medium).")
    parser.add_argument("--region", help="AWS region (otherwise use config/AWS defaults).")
    parser.add_argument("--bot-name", help="Name shown by the chat UI (default: Shanks Bot).")
    parser.add_argument("--system-prompt", help="Override the assistant's system prompt.")
    parser.add_argument(
        "--ssh-cidr",
        help="IPv4 range allowed to SSH (default: 0.0.0.0/0; use your IP/32 for safety).",
    )
    parser.add_argument("--destroy", action="store_true", help="Terminate and remove saved AWS resources.")
    parser.add_argument("--yes", action="store_true", help="Skip the destroy confirmation prompt.")
    return parser.parse_args()


def step(current: int, total: int, message: str) -> None:
    # Show the current phase and remaining work before it starts.
    print(
        "\n[Step {}/{}] {} ({} steps remaining)...".format(
            current, total, message, total - current
        ),
        flush=True,
    )


def print_deployment_checklist() -> None:
    # Print the full roadmap before slow local or AWS operations begin.
    print(
        "Deployment checklist:\n"
        "  1. Verify local tools and AWS credentials\n"
        "  2. Build the frontend locally\n"
        "  3. Create the key pair and security group\n"
        "  4. Launch EC2 and wait for SSH\n"
        "  5. Upload the app files\n"
        "  6. Provision EC2 (packages, Ollama, model, API, Apache)\n"
        "  7. Verify /api/health",
        flush=True,
    )


def read_config(path: Path) -> Dict[str, Any]:
    # A missing personal config is fine; defaults are provided below.
    if not path.exists():
        return {}
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError("Could not read {}: {}".format(path, error)) from error
    if not isinstance(config, dict):
        raise ValueError("The deployment config must contain a JSON object.")
    return config


def choose(value: Any, config: Dict[str, Any], key: str, default: Any) -> Any:
    # Prefer an explicit command-line option, then config, then the default.
    if value is not None:
        return value
    configured_value = config.get(key)
    return default if configured_value is None else configured_value


def resolve_options(args: argparse.Namespace) -> Dict[str, Any]:
    config = read_config(args.config)
    bot_name = choose(args.bot_name, config, "bot_name", "Shanks Bot")
    options = {
        "model": choose(args.model, config, "model", "qwen2.5:0.5b"),
        "name": choose(args.name, config, "name", "shanks-bot"),
        "instance_type": choose(args.instance_type, config, "instance_type", "t3.medium"),
        "region": choose(args.region, config, "region", None),
        "bot_name": bot_name,
        "system_prompt": choose(
            args.system_prompt, config, "system_prompt", DEFAULT_SYSTEM_PROMPT.format(bot_name=bot_name)
        ),
        "ssh_cidr": choose(args.ssh_cidr, config, "ssh_cidr", "0.0.0.0/0"),
    }
    validate_options(options)
    return options


def validate_options(options: Dict[str, Any]) -> None:
    # Keep values safe for AWS tags, remote shell commands, and systemd env files.
    for key in ("model", "name", "instance_type", "bot_name", "system_prompt", "ssh_cidr"):
        if not isinstance(options[key], str) or not options[key].strip():
            raise ValueError("{} must be a non-empty string.".format(key.replace("_", " ").title()))
        if "\n" in options[key] or "\r" in options[key]:
            raise ValueError("{} cannot contain newlines.".format(key.replace("_", " ").title()))
    if len(options["name"]) > 128:
        raise ValueError("The EC2 name must be 128 characters or fewer.")
    if len(options["bot_name"]) > 100 or len(options["system_prompt"]) > 8000:
        raise ValueError("Bot name or system prompt is too long.")
    network = ipaddress.ip_network(options["ssh_cidr"], strict=False)
    if network.version != 4:
        raise ValueError("--ssh-cidr must be an IPv4 CIDR, such as 198.51.100.8/32.")


def run_command(
    command: List[str], cwd: Optional[Path] = None, label: Optional[str] = None
) -> None:
    # Let subprocess show build output and fail immediately if a command fails.
    print(label or "$ {}".format(subprocess.list2cmdline(command)), flush=True)
    subprocess.run(command, cwd=str(cwd) if cwd else None, check=True)


def run_npm(*arguments: str) -> None:
    # Windows executes npm.cmd through cmd.exe; Unix can run npm directly.
    if os.name == "nt":
        run_command(["cmd.exe", "/d", "/s", "/c", "npm.cmd " + " ".join(arguments)], cwd=ROOT / "frontend")
    else:
        run_command(["npm"] + list(arguments), cwd=ROOT / "frontend")


def preflight() -> None:
    # Check tools before creating billable AWS resources.
    for name in ("node", "ssh", "scp"):
        if shutil.which(name) is None:
            raise RuntimeError("{} was not found on PATH. Install it before deploying.".format(name))
    if not shutil.which("npm") and not shutil.which("npm.cmd"):
        raise RuntimeError("npm was not found on PATH. Install Node.js 22 or newer.")

    node_version = subprocess.check_output(["node", "--version"], text=True).strip()
    match = re.match(r"v?(\d+)", node_version)
    if not match or int(match.group(1)) < 22:
        raise RuntimeError("Node.js 22 or newer is required (found {}).".format(node_version))
    print("Local tools ready (Node.js {}).".format(node_version))


def lock_key_permissions(key_path: Path) -> None:
    # OpenSSH rejects private keys that other users can read.
    if os.name == "nt":
        run_command(["icacls", str(key_path), "/inheritance:r"])
        user_name = subprocess.check_output(["whoami"], text=True).strip()
        run_command(["icacls", str(key_path), "/grant:r", "{}:(R)".format(user_name)])
    else:
        key_path.chmod(0o600)


def remove_local_file(path: Path) -> None:
    # Restore delete permission before removing a Windows SSH private key.
    if not path.exists():
        return
    if os.name == "nt":
        user_name = subprocess.check_output(["whoami"], text=True).strip()
        run_command(["icacls", str(path), "/grant", "{}:(F)".format(user_name)])
        os.chmod(str(path), 0o600)
    path.unlink()


def save_state(state: Dict[str, Any]) -> None:
    # Save each created resource as soon as possible for safe cleanup after failure.
    DEPLOY_DIR.mkdir(parents=True, exist_ok=True)
    temporary_path = STATE_PATH.with_suffix(".tmp")
    temporary_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    if os.name != "nt":
        temporary_path.chmod(0o600)
    temporary_path.replace(STATE_PATH)


def load_state() -> Dict[str, Any]:
    if not STATE_PATH.exists():
        raise RuntimeError("No deployment state was found at {}.".format(STATE_PATH))
    state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or not state.get("region"):
        raise RuntimeError("The saved deployment state is invalid; refusing to guess resources.")
    return state


def get_default_vpc(ec2: Any) -> str:
    # Launch into the region's default VPC so this script needs no network setup.
    response = ec2.describe_vpcs(Filters=[{"Name": "isDefault", "Values": ["true"]}])
    if not response["Vpcs"]:
        print("No default VPC was found; creating the region's default VPC.")
        response = ec2.create_default_vpc()
        vpc_id = response["Vpc"]["VpcId"]
        ec2.get_waiter("vpc_available").wait(VpcIds=[vpc_id])
        return vpc_id
    return response["Vpcs"][0]["VpcId"]


def get_default_subnet(ec2: Any, vpc_id: str) -> str:
    # Select a default subnet and explicitly request a public IPv4 address.
    for _ in range(60):
        response = ec2.describe_subnets(
            Filters=[
                {"Name": "vpc-id", "Values": [vpc_id]},
                {"Name": "default-for-az", "Values": ["true"]},
                {"Name": "state", "Values": ["available"]},
            ]
        )
        if response["Subnets"]:
            return response["Subnets"][0]["SubnetId"]
        time.sleep(5)
    raise RuntimeError("The default VPC has no available default subnet in this region.")


def create_key_pair(ec2: Any, name: str, state: Dict[str, Any]) -> Path:
    key_name = "{}-{}".format(re.sub(r"[^A-Za-z0-9-]", "-", name)[:30], uuid.uuid4().hex[:8])
    key_path = DEPLOY_DIR / (key_name + ".pem")
    response = ec2.create_key_pair(KeyName=key_name, KeyType="rsa")
    try:
        DEPLOY_DIR.mkdir(parents=True, exist_ok=True)
        with key_path.open("x", encoding="utf-8") as key_file:
            key_file.write(response["KeyMaterial"])
        lock_key_permissions(key_path)
        state.update({"key_name": key_name, "key_path": str(key_path.resolve())})
        save_state(state)
    except Exception:
        # AWS only returns private key material once, so remove the remote key if saving failed.
        ec2.delete_key_pair(KeyName=key_name)
        remove_local_file(key_path)
        raise
    return key_path


def create_security_group(
    ec2: Any, vpc_id: str, ssh_cidr: str, state: Dict[str, Any]
) -> str:
    # Keep the demo ports explicit; restrict SSH with --ssh-cidr when possible.
    group_name = "shanks-bot-{}".format(uuid.uuid4().hex[:8])
    response = ec2.create_security_group(
        GroupName=group_name,
        Description="Shanks Bot HTTP demo and SSH access",
        VpcId=vpc_id,
    )
    group_id = response["GroupId"]
    state["security_group_id"] = group_id
    save_state(state)
    ec2.create_tags(Resources=[group_id], Tags=[{"Key": "Project", "Value": "Shanks Bot"}])
    ec2.authorize_security_group_ingress(
        GroupId=group_id,
        IpPermissions=[
            {
                "IpProtocol": "tcp",
                "FromPort": 22,
                "ToPort": 22,
                "IpRanges": [{"CidrIp": ssh_cidr, "Description": "SSH administration"}],
            },
            {
                "IpProtocol": "tcp",
                "FromPort": 80,
                "ToPort": 80,
                "IpRanges": [{"CidrIp": "0.0.0.0/0", "Description": "HTTP chatbot demo"}],
            },
        ],
    )
    return group_id


def find_ami(ssm: Any, ec2: Any) -> str:
    # Prefer the public SSM parameter, then use EC2 when SSM access is unavailable.
    from botocore.exceptions import ClientError

    try:
        return ssm.get_parameter(Name=AMI_PARAMETER)["Parameter"]["Value"]
    except ClientError:
        print("SSM AMI lookup failed; falling back to EC2 DescribeImages...", flush=True)

    # Read every matching page before comparing image creation dates.
    pages = ec2.get_paginator("describe_images").paginate(
        Owners=["amazon"],
        Filters=[
            {"Name": "name", "Values": ["al2023-ami-2023*-x86_64"]},
            {"Name": "architecture", "Values": ["x86_64"]},
            {"Name": "state", "Values": ["available"]},
        ],
    )
    images = [
        image
        for page in pages
        for image in page.get("Images", [])
        if "minimal" not in image.get("Name", "").lower() and image.get("CreationDate")
    ]
    if not images:
        raise RuntimeError("No available non-minimal Amazon Linux 2023 x86_64 AMI was found.")
    latest_image = max(images, key=lambda image: image["CreationDate"])
    return latest_image["ImageId"]


def launch_instance(ec2: Any, image_id: str, instance_type: str, key_name: str,
                    group_id: str, subnet_id: str, instance_name: str) -> str:
    # Use a 20 GB gp3 root disk so the model has room to download.
    response = ec2.run_instances(
        ImageId=image_id,
        InstanceType=instance_type,
        MinCount=1,
        MaxCount=1,
        KeyName=key_name,
        NetworkInterfaces=[
            {
                "DeviceIndex": 0,
                "SubnetId": subnet_id,
                "AssociatePublicIpAddress": True,
                "Groups": [group_id],
            }
        ],
        BlockDeviceMappings=[
            {
                "DeviceName": "/dev/xvda",
                "Ebs": {"VolumeSize": 20, "VolumeType": "gp3", "DeleteOnTermination": True},
            }
        ],
        TagSpecifications=[
            {
                "ResourceType": "instance",
                "Tags": [
                    {"Key": "Name", "Value": instance_name},
                    {"Key": "Project", "Value": "Shanks Bot"},
                ],
            },
            {
                "ResourceType": "volume",
                "Tags": [{"Key": "Name", "Value": instance_name + "-root"}],
            },
        ],
    )
    return response["Instances"][0]["InstanceId"]


def wait_for_public_ip(ec2: Any, instance_id: str) -> str:
    # Poll EC2 so the terminal can show a heartbeat while startup is in progress.
    deadline = time.monotonic() + 600
    next_update = time.monotonic() + 15
    while time.monotonic() < deadline:
        response = ec2.describe_instances(InstanceIds=[instance_id])
        instance = response["Reservations"][0]["Instances"][0]
        state = instance["State"]["Name"]
        if state in ("shutting-down", "terminated"):
            raise RuntimeError("The EC2 instance entered state '{}' before becoming ready.".format(state))
        public_ip = instance.get("PublicIpAddress")
        if state == "running" and public_ip:
            return public_ip
        if time.monotonic() >= next_update:
            print("Still waiting for EC2 public IP...", flush=True)
            next_update = time.monotonic() + 15
        time.sleep(5)
    raise RuntimeError("EC2 did not reach running state with a public IPv4 address in time.")


def ssh_base(key_path: Path) -> List[str]:
    # Accept a new EC2 host key on first connection without prompting.
    return [
        "ssh", "-i", str(key_path), "-o", "StrictHostKeyChecking=accept-new",
        "-o", "ConnectTimeout=10",
    ]


def wait_for_ssh(public_ip: str, timeout_seconds: int = 300) -> None:
    # Cloud-init needs time after EC2 starts; report progress during the wait.
    deadline = time.monotonic() + timeout_seconds
    next_update = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((public_ip, 22), timeout=3):
                print("SSH is reachable at {}.".format(public_ip))
                return
        except OSError:
            if time.monotonic() >= next_update:
                print("Still waiting for SSH on {}...".format(public_ip), flush=True)
                next_update = time.monotonic() + 15
            time.sleep(5)
    raise RuntimeError("SSH did not become reachable. Check the instance status and SSH CIDR.")


def systemd_value(value: str) -> str:
    # Quote env-file values so spaces and punctuation remain part of the setting.
    return '"{}"'.format(value.replace("\\", "\\\\").replace('"', '\\"'))


def make_env_file(options: Dict[str, Any]) -> str:
    # Pass only app settings to EC2; AWS credentials stay on the local machine.
    values = {
        "MODEL_NAME": options["model"],
        "BOT_NAME": options["bot_name"],
        "SYSTEM_PROMPT": options["system_prompt"],
    }
    return "".join("{}={}\n".format(key, systemd_value(value)) for key, value in values.items())


def remote_host(public_ip: str) -> str:
    return "ec2-user@{}".format(public_ip)


def upload_app_files(public_ip: str, key_path: Path) -> None:
    host = remote_host(public_ip)
    ssh = ssh_base(key_path)
    run_command(ssh + [host, "mkdir -p ~/chatbot-upload"])

    # Transfer built assets and source; Node.js is not needed on the EC2 instance.
    scp = [
        "scp", "-i", str(key_path), "-o", "StrictHostKeyChecking=accept-new", "-r",
        "frontend/dist", "backend", "deploy",
        "{}:~/chatbot-upload/".format(host),
    ]
    run_command(scp, cwd=ROOT)


def health_check_command(model_name: str) -> str:
    # Check both the API status and the selected model name from the JSON response.
    expected_model = shlex.quote(model_name)
    return (
        "curl --fail --silent http://127.0.0.1/api/health | "
        "python3 -c 'import json,sys; d=json.load(sys.stdin); "
        "print(json.dumps(d)); sys.exit(0 if d.get(\"ok\") is True "
        "and d.get(\"model\") == sys.argv[1] else 1)' {}"
    ).format(expected_model)


def provision_ec2(public_ip: str, key_path: Path, options: Dict[str, Any]) -> None:
    host = remote_host(public_ip)
    ssh = ssh_base(key_path)
    env_base64 = base64.b64encode(make_env_file(options).encode("utf-8")).decode("ascii")
    model = shlex.quote(options["model"])
    health_check = health_check_command(options["model"])
    setup_script = "\n".join(
        [
            "set -e",
            "echo '[EC2 1/5] Updating OS packages and installing Apache, Python, and zstd...'",
            "sudo dnf update -y",
            "sudo dnf install -y httpd python3 python3-pip zstd curl",
            "echo '[EC2 2/5] Installing Ollama...'",
            "curl -fsSL https://ollama.com/install.sh | sh",
            "sudo systemctl enable --now ollama",
            "echo {}".format(shlex.quote(
                "[EC2 3/5] Pulling model {} (this may take a moment)...".format(options["model"])
            )),
            "ollama pull {}".format(model),
            "echo '[EC2 4/5] Setting up Python virtual environment and FastAPI dependencies...'",
            "sudo install -d -o ec2-user -g ec2-user /opt/chatbot/backend /var/www/chatbot",
            "sudo cp -r ~/chatbot-upload/backend/. /opt/chatbot/backend/",
            "sudo python3 -m venv /opt/chatbot/backend/.venv",
            "sudo /opt/chatbot/backend/.venv/bin/pip install -r /opt/chatbot/backend/requirements.txt",
            "echo {} | base64 -d | sudo tee /opt/chatbot/backend/.env >/dev/null".format(env_base64),
            "sudo chown root:ec2-user /opt/chatbot/backend/.env",
            "sudo chmod 640 /opt/chatbot/backend/.env",
            "echo '[EC2 5/5] Configuring Apache httpd, systemd service, and checking /api/health...'",
            "sudo cp -r ~/chatbot-upload/dist/. /var/www/chatbot/",
            "sudo chmod -R a+rX /var/www/chatbot",
            "sudo cp ~/chatbot-upload/deploy/chatbot-api.service /etc/systemd/system/",
            "sudo cp ~/chatbot-upload/deploy/httpd-chatbot.conf /etc/httpd/conf.d/chatbot.conf",
            "sudo sed -i 's/\\r$//' /etc/systemd/system/chatbot-api.service /etc/httpd/conf.d/chatbot.conf",
            'if [ "$(getenforce 2>/dev/null || true)" = "Enforcing" ]; then sudo setsebool -P httpd_can_network_connect 1; fi',
            "sudo httpd -t",
            "sudo systemctl daemon-reload",
            "sudo systemctl enable --now chatbot-api httpd",
            "verified=0",
            "for attempt in $(seq 1 60); do",
            "  if {}; then verified=1; break; fi".format(health_check),
            "  sleep 5",
            "done",
            "test \"$verified\" -eq 1",
        ]
    )
    run_command(ssh + [host, setup_script], label="Running the EC2 setup steps above...")


def verify_deployment(public_ip: str, key_path: Path, model_name: str) -> None:
    # Repeat the health check as a final, separately numbered deployment step.
    run_command(
        ssh_base(key_path) + [remote_host(public_ip), health_check_command(model_name)],
        label="Checking the live /api/health response...",
    )


def build_frontend() -> None:
    # Build on the user's computer so the EC2 instance only serves static files.
    package_lock = ROOT / "frontend" / "package-lock.json"
    install_command = "ci" if package_lock.exists() else "install"
    run_npm(install_command, "--include=optional")
    run_npm("run", "build")


def deploy(options: Dict[str, Any]) -> None:
    print_deployment_checklist()
    # Import boto3 only for deploy/destroy so --help works without extra packages.
    try:
        import boto3
    except ImportError as error:
        raise RuntimeError("Install AWS automation packages with: pip install -r deploy/requirements.txt") from error

    if STATE_PATH.exists():
        raise RuntimeError("{} already exists. Destroy that deployment before creating another.".format(STATE_PATH))

    step(1, 7, "Verifying local tools and AWS credentials")
    preflight()
    session = boto3.Session(region_name=options["region"])
    identity = session.client("sts").get_caller_identity()
    region = session.region_name
    if not region:
        raise RuntimeError("No AWS region is configured. Set AWS_DEFAULT_REGION or pass --region.")
    print("AWS identity verified for account {} in {}.".format(identity["Account"], region))

    step(2, 7, "Installing frontend dependencies and building locally")
    build_frontend()

    state: Dict[str, Any] = {
        "region": region,
        "instance_id": None,
        "security_group_id": None,
        "key_name": None,
        "key_path": None,
        "name": options["name"],
    }
    save_state(state)
    ec2 = session.client("ec2")
    ssm = session.client("ssm")

    step(3, 7, "Creating the key pair and security group")
    vpc_id = get_default_vpc(ec2)
    subnet_id = get_default_subnet(ec2, vpc_id)
    key_path = create_key_pair(ec2, options["name"], state)
    group_id = create_security_group(ec2, vpc_id, options["ssh_cidr"], state)

    step(4, 7, "Launching EC2 and waiting for SSH")
    print("Resolving the latest Amazon Linux 2023 AMI...", flush=True)
    image_id = find_ami(ssm, ec2)
    print("Launching {} ({})...".format(options["name"], options["instance_type"]), flush=True)
    instance_id = launch_instance(
        ec2,
        image_id,
        options["instance_type"],
        state["key_name"],
        group_id,
        subnet_id,
        options["name"],
    )
    state["instance_id"] = instance_id
    save_state(state)

    public_ip = wait_for_public_ip(ec2, instance_id)
    state["public_ip"] = public_ip
    save_state(state)
    wait_for_ssh(public_ip)

    step(5, 7, "Uploading the frontend, backend, and deployment files")
    upload_app_files(public_ip, key_path)

    step(6, 7, "Provisioning EC2 packages, Ollama, model, API, and Apache")
    provision_ec2(public_ip, key_path, options)

    step(7, 7, "Verifying /api/health")
    verify_deployment(public_ip, key_path, options["model"])

    print("\nShanks Bot is ready: http://{}/".format(public_ip), flush=True)
    print("SSH: ssh -i {} ec2-user@{}".format(key_path, public_ip))
    print("Deployment state: {}".format(STATE_PATH))
    print("When finished, run: python deploy.py --destroy")


def resource_is_gone(error: Exception, missing_code: str) -> bool:
    # AWS reports already-removed resources with specific error codes.
    response = getattr(error, "response", {})
    return response.get("Error", {}).get("Code") == missing_code


def wait_for_instance_termination(ec2: Any, instance_id: str, timeout_seconds: int = 600) -> None:
    # Poll EC2 with a heartbeat instead of waiting silently on a long AWS waiter.
    deadline = time.monotonic() + timeout_seconds
    next_update = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            response = ec2.describe_instances(InstanceIds=[instance_id])
        except Exception as error:
            if resource_is_gone(error, "InvalidInstanceID.NotFound"):
                print("The instance is no longer present.", flush=True)
                return
            raise

        reservations = response.get("Reservations", [])
        if not reservations or not reservations[0].get("Instances"):
            print("The instance is no longer present.", flush=True)
            return
        state = reservations[0]["Instances"][0]["State"]["Name"]
        if state == "terminated":
            print("Instance termination confirmed.", flush=True)
            return
        if time.monotonic() >= next_update:
            print("Still waiting for EC2 termination (current state: {})...".format(state), flush=True)
            next_update = time.monotonic() + 15
        time.sleep(5)
    raise RuntimeError("The EC2 instance did not terminate before the wait timed out.")


def destroy(args: argparse.Namespace) -> None:
    # Read saved IDs so teardown removes only resources this script created.
    try:
        import boto3
    except ImportError as error:
        raise RuntimeError("Install AWS automation packages with: pip install -r deploy/requirements.txt") from error

    state = load_state()
    print("This will remove the saved Shanks Bot deployment:", flush=True)
    print("  Instance: {}".format(state.get("instance_id") or "none"))
    print("  Security group: {}".format(state.get("security_group_id") or "none"))
    print("  Region: {}".format(state["region"]), flush=True)
    if not args.yes and input("Continue? Type 'yes' to confirm: ").strip().lower() != "yes":
        print("Destroy cancelled.", flush=True)
        return

    print(
        "Teardown checklist:\n"
        "  1. Request EC2 instance termination\n"
        "  2. Wait for termination\n"
        "  3. Delete the security group\n"
        "  4. Delete the key pair and local state",
        flush=True,
    )
    session = boto3.Session(region_name=state["region"])
    session.client("sts").get_caller_identity()
    ec2 = session.client("ec2")
    instance_id = state.get("instance_id")
    termination_requested = False

    step(1, 4, "Terminating EC2 instance")
    if instance_id:
        try:
            details = ec2.describe_instances(InstanceIds=[instance_id])
            instance = details["Reservations"][0]["Instances"][0]
            if instance["State"]["Name"] != "terminated":
                ec2.terminate_instances(InstanceIds=[instance_id])
                termination_requested = True
                print("Termination requested for {}.".format(instance_id), flush=True)
            else:
                print("Instance is already terminated.", flush=True)
        except Exception as error:
            if not resource_is_gone(error, "InvalidInstanceID.NotFound"):
                raise
            print("Instance was already removed.", flush=True)
    else:
        print("No instance ID was saved; skipping.", flush=True)

    step(2, 4, "Waiting for termination")
    if termination_requested:
        wait_for_instance_termination(ec2, instance_id)
    else:
        print("No termination wait is needed.", flush=True)

    step(3, 4, "Deleting security group")
    group_id = state.get("security_group_id")
    if group_id:
        try:
            ec2.delete_security_group(GroupId=group_id)
            print("Security group deleted.")
        except Exception as error:
            if not resource_is_gone(error, "InvalidGroup.NotFound"):
                raise
            print("Security group was already removed.", flush=True)
    else:
        print("No security group ID was saved; skipping.", flush=True)

    step(4, 4, "Deleting key pair and local state")
    key_name = state.get("key_name")
    if key_name:
        try:
            ec2.delete_key_pair(KeyName=key_name)
            print("EC2 key pair deleted.")
        except Exception as error:
            if not resource_is_gone(error, "InvalidKeyPair.NotFound"):
                raise
            print("EC2 key pair was already removed.", flush=True)
    else:
        print("No key pair name was saved; skipping.", flush=True)

    key_path = state.get("key_path")
    if key_path:
        local_key_path = Path(key_path).resolve()
        if DEPLOY_DIR.resolve() not in local_key_path.parents:
            raise RuntimeError("Saved key path is outside .deploy; refusing to remove it.")
        remove_local_file(local_key_path)
    STATE_PATH.unlink(missing_ok=True)
    print("Deployment removed. Check the AWS console for any manually created resources.", flush=True)


def main() -> int:
    args = parse_args()
    try:
        if args.destroy:
            destroy(args)
        else:
            deploy(resolve_options(args))
    except Exception as error:
        print("Error: {}".format(error), file=sys.stderr)
        if STATE_PATH.exists():
            print("Partial deployment state remains at {}. Run python deploy.py --destroy after fixing the issue.".format(STATE_PATH), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
