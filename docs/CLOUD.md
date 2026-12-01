# Cloud: QNX-in-QEMU fallback VM and static-site hosting

Nothing in this file has been created in any cloud account. Every step that needs a login or a
billing account is the repo owner's to run. Prices were read from
public pages on 2026-12-01 and are approximate — check the provider's pricing page before launching.

## 0. When to use this

Every committed QNX log was produced locally: a QNX 8.0 **x86_64** guest under QEMU **TCG** (pure emulation)
on an Apple Silicon laptop (`make qnx-lanes`, docs/QNX_BUILD.md). aarch64 is cross-compiled only; no aarch64
image has been booted (the QEMU-virt startup is not part of the installed SDP). A cloud VM is an optional way
to reproduce the same x86_64 lane faster (KVM instead of TCG) or to run it in CI. The host lane (`make test`,
`make demo-host`, `make verify`) never needs the cloud.

### The one fact that decides the instance type

KVM accelerates a guest **of the same architecture as the host**. Our target image is **x86_64**, so any x86_64 VM
with nested virtualization runs it with KVM, and any x86_64 VM runs it with TCG exactly as on the laptop.

| Host | Guest | Accelerator | Notes |
|---|---|---|---|
| x86_64 cloud VM with nested virt (AWS C8i, GCP N2) | QNX **x86_64** image (the committed lane) | KVM (nested) | the recommended option; same image as `make qnx-image` |
| x86_64 cloud VM (any) | QNX **x86_64** image | TCG (pure emulation) | identical to the laptop lane; works without nested virt; we publish **no timing**, only functional pass/fail |
| arm64 **bare metal** (AWS `c7g.metal`) | QNX **aarch64** image | KVM | future aarch64 lane only; needs the QEMU-virt BSP, which is not installed; ~12× the hourly price of a C8i |

AWS documents nested virtualization only for Intel families (C7i/C8i/M8i/R8i/…); Graviton non-metal
instances do not offer it, hence `c7g.metal` for aarch64 + KVM. GCP nested virtualization is likewise
Intel-only (N2 is fine; Arm C4A/T2A is not).

**Recommendation:** an x86_64 VM with nested virtualization (KVM) running the same x86_64 image; plain TCG on
any x86_64 VM also works and matches the committed lane exactly.

## 1. AWS (C8i with nested virtualization, or c7g.metal)

Reference: <https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/amazon-ec2-nested-virtualization.html>
(nested virtualization: C8i/M8i/R8i and C7i families, KVM and Hyper-V as L1, no extra charge).

Approximate on-demand, us-east-1: `c8i.xlarge` (4 vCPU, 8 GiB) ≈ $0.19/h; `c8i.2xlarge` ≈ $0.37/h;
`c7g.metal` (64 vCPU) ≈ $2.32/h. A 6-hour QNX session on `c8i.2xlarge` ≈ $2.3 + EBS (~$0.01/h for 30 GB gp3).

```bash
# 0) prerequisites (owner): AWS account, `aws configure` with an IAM user/role allowed ec2:*; a key pair.
REGION=us-east-1
aws ec2 describe-instance-types --region $REGION --instance-types c8i.2xlarge \
  --query "InstanceTypes[].ProcessorInfo.SupportedFeatures"          # must list nested-virtualization

# 1) Ubuntu 24.04 AMI (x86_64) from Canonical's public SSM parameter
AMI=$(aws ssm get-parameter --region $REGION \
  --name /aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id \
  --query Parameter.Value --output text)

# 2) launch with nested virtualization; SSH only from your IP
MYIP=$(curl -fsS https://checkip.amazonaws.com)/32
SG=$(aws ec2 create-security-group --region $REGION --group-name lockstep-qnx --description "lockstep qnx" --query GroupId --output text)
aws ec2 authorize-security-group-ingress --region $REGION --group-id $SG --protocol tcp --port 22 --cidr $MYIP
aws ec2 run-instances --region $REGION --image-id $AMI --instance-type c8i.2xlarge \
  --cpu-options "NestedVirtualization=enabled" --key-name <your-key> --security-group-ids $SG \
  --block-device-mappings 'DeviceName=/dev/sda1,Ebs={VolumeSize=30,VolumeType=gp3}' \
  --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=lockstep-qnx}]' \
  --instance-initiated-shutdown-behavior terminate
# (A future aarch64+KVM lane would use .../server/24.04/stable/current/arm64/... and --instance-type c7g.metal.)
```

## 2. GCP (N2 with nested virtualization)

Reference: <https://cloud.google.com/compute/docs/instances/nested-virtualization/enabling> (Intel only).
Approximate: `n2-standard-8` (8 vCPU, 32 GB) ≈ $0.39/h in us-central1.

```bash
gcloud compute instances create lockstep-qnx --zone=us-central1-a \
  --machine-type=n2-standard-8 --enable-nested-virtualization --min-cpu-platform="Intel Cascade Lake" \
  --image-family=ubuntu-2404-lts-amd64 --image-project=ubuntu-os-cloud --boot-disk-size=30GB
```

## 3. On the VM (either cloud)

```bash
sudo apt-get update && sudo apt-get install -y qemu-system-arm qemu-system-x86 qemu-utils cpu-checker \
  clang make git python3 libosmesa6 libgl1 libegl1
kvm-ok                                    # x86 VM: "KVM acceleration can be used" => nested virt works
sudo usermod -aG kvm "$USER" && newgrp kvm
curl -LsSf https://astral.sh/uv/0.6.14/install.sh | sh     # same uv as the lock files
git clone <your repo URL> lockstep && cd lockstep && make setup && make test   # host lane sanity
```

The QNX SDP is **not** downloadable to a cloud VM by us: install it on the VM yourself with QNX Software
Center (Linux host) under your own licence, into `~/qnx800`, exactly as in `docs/SETUP_QNX.md` §3.
Check your licence terms permit installing on a VM you control (plan: email licensing@qnx.com, §5 of
SETUP_QNX.md). Then:

```bash
make qnx-build qnx-image           # cross-compile + mkqnximage --secpol (SYS scripts in qnx/)
QEMU_ACCEL=kvm make qnx-run        # x86_64 image on an x86_64 VM: kvm with nested virt, else QEMU_ACCEL=tcg
bash tools/licence_guard.sh        # scrubbed logs only; no timing; no images leave the VM
```

`qnx/run_qemu.sh` honours `QEMU_ACCEL` (`tcg` on an Apple Silicon Mac, since HVF cannot run an x86_64 guest;
`kvm` or `tcg` in the cloud). Copy back only `evidence/qnx/<run>/` (`scp -r`), never images.

**Stop paying:** `aws ec2 terminate-instances --instance-ids <id>` / `gcloud compute instances delete lockstep-qnx`.
`--instance-initiated-shutdown-behavior terminate` makes `sudo shutdown -h now` on AWS end billing too.
Licence hygiene: delete `~/qnx800` and `~/.qnx` before terminating if the disk could be snapshotted.

## 4. Static site — GitHub Pages

Workflow: `.github/workflows/pages.yml` (builds `web/` with `make site`, uploads `web/dist`, deploys with
`actions/deploy-pages`). It needs a public GitHub repo (hackathon requirement anyway) and one setting:

1. The repo owner creates and pushes the public repo (no agent or script here does that).
2. GitHub → repo **Settings → Pages → Build and deployment → Source: GitHub Actions**.
3. Push to `main` (or run the workflow manually: Actions → pages → Run workflow).
4. Site URL: `https://<owner>.github.io/<repo>/`. The workflow exports `LOCKSTEP_BASE=/<repo>/`, which
   FRONT's `web/vite.config` uses as Vite `base` (default `./` also works under a project path).

Tested locally: `make site` builds `web/dist` (FRONT's Vite app) on the Mac; the workflow YAML parses and pins every action to a full commit SHA (resolved via the
GitHub API on 2026-12-01). The deploy itself can only be tested after the repo exists.

Cost: GitHub Pages and Actions minutes are free for public repositories.
