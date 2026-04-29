#!/usr/bin/env python3
"""Generate a self-signed TLS certificate for the llm-budget-enforcer webhook.

Creates a self-signed CA, issues a server cert with the correct SANs (DNS names
+ webhook pod IP), stores both in a Kubernetes Secret, then patches the
MutatingWebhookConfiguration to use the webhook pod's VPC IP directly.

EKS note: the managed control plane connects to webhooks via cross-account ENIs
in the customer VPC. Pod IPs (VPC CIDRs via the VPC CNI) are directly routable
from those ENIs; ClusterIP and NodePort routing through kube-proxy iptables is
not available from outside the node network. Pointing the webhook URL at the
pod IP bypasses this limitation.

The script avoids `rollout restart` because EKS does not guarantee pod IP
stability across pod recreation. Instead it applies the Secret and then kills
PID 1 inside the container — Kubernetes restarts just the container, preserving
the pod network namespace and IP address.

Usage:
    uv run scripts/gen_webhook_cert.py

Re-run any time the webhook pod is replaced (new pod = new IP).
"""
import base64
import datetime
import ipaddress
import json
import platform
import subprocess
import sys
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

NAMESPACE    = "llm-budget-enforcer"
SERVICE_NAME = "llm-budget-enforcer-webhook"
SECRET_NAME  = "llm-budget-enforcer-webhook-tls"
WEBHOOK_CFG  = "llm-budget-enforcer"
POD_PORT     = 8443

DNS_SANS = [
    f"{SERVICE_NAME}.{NAMESPACE}.svc",
    f"{SERVICE_NAME}.{NAMESPACE}.svc.cluster.local",
]


def _gen_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _key_pem(key: rsa.RSAPrivateKey) -> bytes:
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )


def _gen_ca() -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    key = _gen_key()
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "llm-budget-enforcer-ca")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    return key, cert


def _gen_server_cert(
    ca_key: rsa.RSAPrivateKey,
    ca_cert: x509.Certificate,
    pod_ip: str,
) -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    key = _gen_key()
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, SERVICE_NAME)])
    now = datetime.datetime.now(datetime.timezone.utc)

    sans: list[x509.GeneralName] = [x509.DNSName(s) for s in DNS_SANS]
    sans.append(x509.IPAddress(ipaddress.ip_address(pod_ip)))

    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    return key, cert


def _kubectl_json(*args: str) -> dict:  # type: ignore[type-arg]
    result = subprocess.run(["kubectl", *args], capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        sys.exit(result.returncode)
    return json.loads(result.stdout)  # type: ignore[no-any-return]


def _kubectl(*args: str) -> None:
    result = subprocess.run(["kubectl", *args], capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        sys.exit(result.returncode)
    if result.stdout.strip():
        print(result.stdout.strip())


def _webhook_pod() -> tuple[str, str, bool]:
    """Return (podIP, podName, is_ready) for the webhook pod.

    Waits up to 60 s for a pod with an assigned IP to appear.  The pod may be
    in CrashLoopBackOff (bootstrap case, TLS Secret not yet created) — that is
    fine; the IP is assigned before containers start.
    """
    deadline = time.time() + 60
    while True:
        pods = _kubectl_json(
            "get", "pods", "-n", NAMESPACE,
            "-l", f"app={SERVICE_NAME}",
            "-o", "json",
        )
        items = [
            p for p in pods.get("items", [])
            if p.get("status", {}).get("podIP")
        ]
        if items:
            pod = items[0]
            pod_ip: str   = pod["status"]["podIP"]
            pod_name: str = pod["metadata"]["name"]
            conditions    = pod.get("status", {}).get("conditions", [])
            is_ready      = any(
                c.get("type") == "Ready" and c.get("status") == "True"
                for c in conditions
            )
            print(f"  webhook pod: {pod_name}  podIP: {pod_ip}  ready: {is_ready}")
            return pod_ip, pod_name, is_ready

        if time.time() >= deadline:
            print(
                f"Error: no pods with an IP found for app={SERVICE_NAME} in {NAMESPACE}.\n"
                "Run the deploy step first:\n"
                "  REGISTRY=<ecr-uri> uv run scripts/deploy.py",
                file=sys.stderr,
            )
            sys.exit(1)
        print("  Waiting for webhook pod to be scheduled ...")
        time.sleep(5)


def _apply_secret(tls_crt: bytes, tls_key: bytes) -> None:
    secret = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": SECRET_NAME, "namespace": NAMESPACE},
        "type": "kubernetes.io/tls",
        "data": {
            "tls.crt": base64.b64encode(tls_crt).decode(),
            "tls.key": base64.b64encode(tls_key).decode(),
        },
    }
    result = subprocess.run(
        ["kubectl", "apply", "-f", "-"],
        input=json.dumps(secret),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        sys.exit(result.returncode)
    print(result.stdout.strip())


_VENV_PYTHON = "/app/.venv/bin/python3"


def _wait_for_cert_propagation(pod_name: str, expected_ip: str, timeout: int = 120) -> None:
    """Poll until the kubelet has synced the new Secret into the pod's volume mount.

    Uses the venv Python (which has the `cryptography` package) to decode the PEM
    cert and check the IP SAN, rather than relying on any system binary.
    """
    # Parse the cert's IP SANs by decoding the DER from PEM and scanning raw bytes.
    # This avoids importing cryptography inside the pod (it's a dev-only dep here).
    check = (
        "import base64; "
        "data = open('/tls/tls.crt','rb').read(); "
        "pem = [l for l in data.split(b'\\n') if l and not l.startswith(b'---')]; "
        "der = base64.b64decode(b''.join(pem)); "
        f"ip = bytes([{', '.join(str(int(x)) for x in expected_ip.split('.'))}]); "
        "found = any(der[i:i+4] == ip for i in range(len(der)-3)); "
        "exit(0 if found else 1)"
    )
    deadline = time.time() + timeout
    while True:
        result = subprocess.run(
            ["kubectl", "exec", "-n", NAMESPACE, pod_name, "--",
             _VENV_PYTHON, "-c", check],
            capture_output=True, text=True,
            env={**os.environ, **({"MSYS_NO_PATHCONV": "1"} if platform.system() == "Windows" else {})},
        )
        if result.returncode == 0:
            print("  Secret volume updated on pod.")
            return
        remaining = int(deadline - time.time())
        if remaining <= 0:
            print(
                f"  WARNING: Secret did not propagate within {timeout}s. "
                "Proceeding anyway — uvicorn may start with the wrong cert.",
                file=sys.stderr,
            )
            return
        print(f"  Waiting for kubelet to sync Secret ({remaining}s remaining) ...")
        time.sleep(10)


def _restart_container(pod_name: str) -> None:
    """Send SIGTERM to PID 1 inside the container via the venv Python.

    k8s restarts the container; the pod network namespace (and IP) is preserved.
    """
    print("  Sending SIGTERM to uvicorn (PID 1) ...")
    subprocess.run(
        ["kubectl", "exec", "-n", NAMESPACE, pod_name, "--",
         _VENV_PYTHON, "-c", "import os, signal; os.kill(1, signal.SIGTERM)"],
        capture_output=True, text=True,
        env={**__import__("os").environ, "MSYS_NO_PATHCONV": "1"},
        # The process dies and the exec channel closes — that is expected
    )
    # Give the container time to exit before we wait for Ready
    time.sleep(10)
    _kubectl(
        "wait", "pod", pod_name, "-n", NAMESPACE,
        "--for=condition=Ready", "--timeout=60s",
    )
    print("  Container restarted.")


def _ensure_webhook_exists() -> None:
    """Create the MutatingWebhookConfiguration from the YAML if it doesn't exist."""
    result = subprocess.run(
        ["kubectl", "get", "mutatingwebhookconfiguration", WEBHOOK_CFG],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        print(f"  {WEBHOOK_CFG} not found — creating from k8s/mutatingwebhookconfiguration.yaml ...")
        _kubectl("apply", "-f", "k8s/mutatingwebhookconfiguration.yaml")


def _patch_webhook(webhook_url: str, ca_bundle: str) -> None:
    _ensure_webhook_exists()
    current = _kubectl_json("get", "mutatingwebhookconfiguration", WEBHOOK_CFG, "-o", "json")
    webhooks = current["webhooks"]
    for wh in webhooks:
        wh["clientConfig"].pop("service", None)
        wh["clientConfig"]["url"] = webhook_url
        wh["clientConfig"]["caBundle"] = ca_bundle
    # Use replace (not patch) so we can atomically remove service and add url
    # without merge-patch leaving stale fields.
    current["webhooks"] = webhooks
    result = subprocess.run(
        ["kubectl", "replace", "-f", "-"],
        input=json.dumps(current),
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        sys.exit(result.returncode)
    print(result.stdout.strip())


def main() -> None:
    # Step 1: get the current pod IP so we can include it in the cert SANs.
    print("Looking up current webhook pod IP ...")
    pod_ip, pod_name, was_ready = _webhook_pod()

    print("Generating CA ...")
    ca_key, ca_cert = _gen_ca()
    ca_bundle = base64.b64encode(ca_cert.public_bytes(serialization.Encoding.PEM)).decode()

    print(f"Generating server cert (SANs: {', '.join(DNS_SANS)}, {pod_ip}) ...")
    server_key, server_cert = _gen_server_cert(ca_key, ca_cert, pod_ip)
    tls_crt = server_cert.public_bytes(serialization.Encoding.PEM)
    tls_key = _key_pem(server_key)

    # Step 2: write the cert into the Secret.
    print(f"Applying Secret {SECRET_NAME} ...")
    _apply_secret(tls_crt, tls_key)

    if was_ready:
        # Pod is already serving with an old cert — wait for kubelet to sync the
        # updated Secret into the volume, then restart uvicorn in-place so it
        # picks up the new cert without changing the pod IP.
        print("Waiting for Secret to propagate to pod volume ...")
        _wait_for_cert_propagation(pod_name, pod_ip)
        print("Restarting uvicorn inside pod (pod IP preserved) ...")
        _restart_container(pod_name)
    else:
        # Bootstrap: pod is starting for the first time (CrashLoopBackOff because
        # the TLS Secret didn't exist yet).  Now that the Secret exists the kubelet
        # will sync the files and the container will start on its next retry.
        print("Waiting for webhook pod to become Ready (bootstrap, no restart needed) ...")
        _kubectl(
            "wait", "pod", pod_name, "-n", NAMESPACE,
            "--for=condition=Ready", "--timeout=120s",
        )
        print("  Pod is Ready.")

    # Step 3: verify the pod IP did not change (it shouldn't, but be explicit).
    print("Confirming pod IP ...")
    final_ip, _, _ = _webhook_pod()
    if final_ip != pod_ip:
        print(
            f"ERROR: pod IP changed from {pod_ip} to {final_ip} unexpectedly. "
            "Re-run this script to regenerate the cert for the new IP.",
            file=sys.stderr,
        )
        sys.exit(1)

    webhook_url = f"https://{pod_ip}:{POD_PORT}/mutate"

    # Step 4: patch the MutatingWebhookConfiguration.
    print(f"Patching MutatingWebhookConfiguration/{WEBHOOK_CFG} ...")
    _patch_webhook(webhook_url, ca_bundle)

    print("\nDone.")
    print(f"URL    : {webhook_url}")
    print(f"IP SAN : {pod_ip}")
    print("\nNOTE: Re-run this script if the webhook pod is ever replaced (new pod = new IP).")


if __name__ == "__main__":
    main()
