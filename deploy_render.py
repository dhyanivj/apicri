"""Deploy this FastAPI app to Render using the RENDER_API key in .local.env."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

import requests

RENDER_API_BASE = "https://api.render.com/v1"


def load_render_api_key(env_path: Path = Path(".local.env")) -> str:
    """Read RENDER_API from environment or .local.env."""
    if os.environ.get("RENDER_API"):
        return os.environ["RENDER_API"].strip()
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and line.startswith("RENDER_API="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise RuntimeError("RENDER_API key not found in environment or .local.env")


def normalize_repo_url(repo: str) -> str:
    """Convert git remote URLs into an HTTPS repository URL accepted by Render."""
    repo = repo.strip()
    if repo.startswith("git@github.com:"):
        repo = "https://github.com/" + repo[len("git@github.com:") :]
    if repo.endswith(".git"):
        repo = repo[:-4]
    return repo


def detect_git_remote() -> str | None:
    """Return origin remote URL if configured in the local git repository."""
    result = subprocess.run(
        ["git", "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == 0 and result.stdout.strip():
        return normalize_repo_url(result.stdout)
    return None


def get_owner_id(headers: dict[str, str]) -> str:
    """Fetch the primary Render owner/workspace ID for the API key."""
    resp = requests.get(f"{RENDER_API_BASE}/owners", headers=headers, timeout=15)
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, list) and data:
        return data[0]["owner"]["id"]
    if isinstance(data, dict) and "owner" in data:
        return data["owner"]["id"]
    raise RuntimeError(f"Unexpected /owners response: {data}")


def find_existing_service(headers: dict[str, str], name: str) -> dict | None:
    """Find an existing Render service by name."""
    resp = requests.get(
        f"{RENDER_API_BASE}/services",
        headers=headers,
        params={"name": name, "limit": 20},
        timeout=15,
    )
    resp.raise_for_status()
    for entry in resp.json():
        service = entry.get("service", entry)
        if service.get("name") == name:
            return service
    return None


def deploy_to_render(repo_url: str, name: str, branch: str, region: str) -> None:
    """Create or redeploy the Render web service."""
    api_key = load_render_api_key()
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }

    existing = find_existing_service(headers, name)
    if existing:
        service_id = existing["id"]
        print(f"Found existing service {name} ({service_id}); triggering deploy...")
        resp = requests.post(
            f"{RENDER_API_BASE}/services/{service_id}/deploys",
            headers=headers,
            json={"clearCache": "do_not_clear"},
            timeout=20,
        )
        resp.raise_for_status()
        deploy = resp.json() if resp.text.strip() else {}
        url = existing.get("serviceDetails", {}).get("url")
        if deploy:
            print(f"Deploy triggered: id={deploy.get('id')} status={deploy.get('status')}")
        else:
            print(f"Deploy triggered (HTTP {resp.status_code})")
        if url:
            print(f"Service URL: {url}")
        return

    owner_id = get_owner_id(headers)
    payload = {
        "type": "web_service",
        "name": name,
        "ownerId": owner_id,
        "repo": normalize_repo_url(repo_url),
        "branch": branch,
        "autoDeploy": "yes",
        "serviceDetails": {
            "env": "python",
            "plan": "free",
            "region": region,
            "envSpecificDetails": {
                "buildCommand": "pip install -r requirements.txt",
                "startCommand": "uvicorn main:app --host 0.0.0.0 --port $PORT",
            },
        },
    }

    resp = requests.post(
        f"{RENDER_API_BASE}/services",
        headers=headers,
        json=payload,
        timeout=30,
    )
    if resp.status_code not in (200, 201):
        print(f"Render API error ({resp.status_code}): {resp.text}", file=sys.stderr)
        resp.raise_for_status()

    result = resp.json()
    service = result.get("service", result)
    service_id = service.get("id")
    url = service.get("serviceDetails", {}).get("url")
    print(f"Created Render service: id={service_id} name={service.get('name')}")
    if url:
        print(f"Service URL: {url}")
    if result.get("deployId"):
        print(f"Initial deploy ID: {result['deployId']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Deploy FastAPI Cricket API to Render")
    parser.add_argument("--repo", help="GitHub repository URL (defaults to git origin)")
    parser.add_argument("--name", default="apicric", help="Render service name")
    parser.add_argument("--branch", default="main", help="Git branch to deploy")
    parser.add_argument("--region", default="oregon", help="Render region")
    args = parser.parse_args()

    repo_url = args.repo or detect_git_remote()
    if not repo_url:
        print(
            "Error: No --repo URL supplied and no git 'origin' remote configured.",
            file=sys.stderr,
        )
        sys.exit(1)

    deploy_to_render(repo_url=repo_url, name=args.name, branch=args.branch, region=args.region)


if __name__ == "__main__":
    main()
