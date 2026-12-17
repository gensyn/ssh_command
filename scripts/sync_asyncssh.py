"""Sync the asyncssh minimum version with Home Assistant requirements."""

import json
import re
import sys
from pathlib import Path


DEPENDENCY_NAME = re.compile(r"^asyncssh(?=$|[=<>!~;\[ \t])", re.IGNORECASE)
UPSTREAM_PIN = re.compile(r"asyncssh==([0-9][A-Za-z0-9.!+_-]*)")
LOCAL_REQUIREMENT = re.compile(r"asyncssh(?:==|>=|<=|~=|!=|>|<)[^\s]+")


def sync(upstream_path: Path, manifest_path: Path, requirements_path: Path) -> None:
    """Update both local requirements after validating all input files."""
    upstream_requirements = [
        line for line in upstream_path.read_text(encoding="utf-8").splitlines()
        if DEPENDENCY_NAME.match(line)
    ]
    match = UPSTREAM_PIN.fullmatch(upstream_requirements[0]) if len(upstream_requirements) == 1 else None
    if not match:
        raise ValueError("Expected exactly one pinned asyncssh requirement in Home Assistant")
    requirement = f"asyncssh>={match.group(1)}"

    manifest_text = manifest_path.read_text(encoding="utf-8")
    manifest = json.loads(manifest_text)
    manifest_requirements = [
        item for item in manifest["requirements"] if DEPENDENCY_NAME.match(item)
    ]
    if len(manifest_requirements) != 1 or not LOCAL_REQUIREMENT.fullmatch(manifest_requirements[0]):
        raise ValueError("Expected exactly one asyncssh requirement in manifest.json")
    old_manifest_requirement = json.dumps(manifest_requirements[0])
    if manifest_text.count(old_manifest_requirement) != 1:
        raise ValueError("Could not uniquely locate the asyncssh requirement in manifest.json")
    updated_manifest = manifest_text.replace(old_manifest_requirement, json.dumps(requirement), 1)

    requirements_text = requirements_path.read_text(encoding="utf-8")
    local_requirements = [
        line for line in requirements_text.splitlines() if DEPENDENCY_NAME.match(line)
    ]
    if len(local_requirements) != 1 or not LOCAL_REQUIREMENT.fullmatch(local_requirements[0]):
        raise ValueError("Expected exactly one asyncssh requirement in requirements.txt")
    updated_requirements = re.sub(
        rf"(?m)^{re.escape(local_requirements[0])}$", requirement, requirements_text, count=1
    )

    manifest_path.write_text(updated_manifest, encoding="utf-8")
    requirements_path.write_text(updated_requirements, encoding="utf-8")


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    sync(Path(sys.argv[1]), root / "manifest.json", root / "requirements.txt")
