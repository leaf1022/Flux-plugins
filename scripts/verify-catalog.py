#!/usr/bin/env python3
import argparse
import json
import subprocess
from pathlib import Path
from typing import Any


REQUIRED_PACKAGES = {("linux", "x86_64"), ("linux", "aarch64")}


def fetch_release_assets(repository: str) -> dict[str, dict[str, str]]:
    result = subprocess.run(
        [
            "gh",
            "api",
            f"repos/{repository}/releases?per_page=100",
            "--paginate",
            "--jq",
            '.[] | .tag_name as $tag | .assets[] | [$tag, .name, (.digest // "")] | @tsv',
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"could not read releases: {result.stderr.strip()}")

    releases: dict[str, dict[str, str]] = {}
    for line in result.stdout.splitlines():
        tag, name, digest = (line.split("\t", 2) + ["", ""])[:3]
        if not tag or not name:
            raise RuntimeError("GitHub returned an invalid release asset")
        assets = releases.setdefault(tag, {})
        if name in assets:
            raise RuntimeError(f"release {tag} contains duplicate asset {name}")
        assets[name] = digest
    return releases


def package_name(package: Any) -> str:
    if not isinstance(package, dict):
        return ""
    url = package.get("url")
    return url.rsplit("/", 1)[-1] if isinstance(url, str) else ""


def verify_plugin_packages(
    plugin_id: str,
    plugin: dict[str, Any],
    release_assets: dict[str, str],
) -> list[str]:
    errors = []
    packages = plugin.get("packages")
    if not isinstance(packages, list):
        return [f"{plugin_id} has no package list"]

    found_targets: set[tuple[str, str]] = set()
    for package in packages:
        if not isinstance(package, dict):
            errors.append(f"{plugin_id} has an invalid package entry")
            continue

        platform = package.get("platform")
        arch = package.get("arch")
        target = (platform, arch)
        if target not in REQUIRED_PACKAGES:
            errors.append(f"{plugin_id} has unsupported package target {platform}/{arch}")
            continue
        if target in found_targets:
            errors.append(f"{plugin_id} contains duplicate {platform}/{arch} packages")
            continue
        found_targets.add(target)

        name = package_name(package)
        expected = package.get("sha256")
        actual = release_assets.get(name)
        if not name:
            errors.append(f"{plugin_id} has a package without a URL")
        elif actual is None:
            errors.append(f"{plugin_id} is missing release asset {name}")
        elif not isinstance(expected, str) or actual != f"sha256:{expected}":
            errors.append(
                f"{plugin_id} digest mismatch for {name}: catalog={expected or '<missing>'} release={actual or '<missing>'}"
            )

    for platform, arch in sorted(REQUIRED_PACKAGES - found_targets):
        errors.append(f"{plugin_id} is missing {platform}/{arch} package")
    return errors


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify catalog assets against GitHub Release digests.")
    parser.add_argument("--index", type=Path, default=Path("index.json"))
    parser.add_argument("--repository", required=True)
    args = parser.parse_args()

    catalog = json.loads(args.index.read_text(encoding="utf-8"))
    errors = []
    try:
        releases = fetch_release_assets(args.repository)
    except RuntimeError as error:
        raise SystemExit(f"catalog verification failed:\n- {error}") from error

    for plugin in catalog.get("plugins", []):
        if not isinstance(plugin, dict):
            errors.append("catalog contains an invalid plugin entry")
            continue
        plugin_id = plugin.get("id")
        if not isinstance(plugin_id, str) or not plugin_id:
            errors.append("catalog entry has no valid plugin id")
            continue
        assets = releases.get(plugin_id)
        if assets is None:
            errors.append(f"{plugin_id} has no GitHub Release")
            continue
        errors.extend(verify_plugin_packages(plugin_id, plugin, assets))

    if errors:
        raise SystemExit("catalog verification failed:\n- " + "\n- ".join(errors))
    package_count = sum(
        len(plugin.get("packages", []))
        for plugin in catalog.get("plugins", [])
        if isinstance(plugin, dict) and isinstance(plugin.get("packages", []), list)
    )
    print(f"verified {package_count} catalog packages across {len(catalog.get('plugins', []))} plugins")


if __name__ == "__main__":
    main()
