"""Plain downloads: binaries, installers, release tarballs. Stored under box/files/<name>/<version>/."""

from pathlib import Path

from outpost.config import Mirrors
from outpost.http import Http, sha256_file
from outpost.needs import FileNeed


def fetch(needs: list[FileNeed], box: Path, mirrors: Mirrors, log=print) -> dict:
    """Download each file that is not in the box yet. One file that fails does not stop the others.

    A file with a sha256 must match it: a download that does not is refused, and a file already in
    the box that does not (fetched before the pin, or changed) is downloaded again.

    Returns:
        {"downloaded": n, "skipped": n, "failed": ["<name> <version>: <why>", ...]}.
    """
    http = Http()
    done, skipped, failed = 0, 0, []
    for need in needs:
        dest = box / "files" / need.name / need.version / need.filename
        if dest.exists() and need.sha256 and sha256_file(dest) != need.sha256:
            log(f"    {need.name} {need.version}: the file in the box does not match its sha256; fetching it again")
            dest.unlink()
        if dest.exists():
            skipped += 1
            continue
        url = rewrite(need.url, mirrors)
        log(f"    {need.name} {need.version}  <- {url}")
        try:
            http.download(url, dest, sha256=need.sha256)
            done += 1
        except Exception as e:  # keep going; the summary lists it
            failed.append(f"{need.name} {need.version}: {e}")
            log(f"    FAILED {need.name} {need.version}: {e}")
    log(f"    {done} downloaded, {skipped} already in box" + (f", {len(failed)} failed" if failed else ""))
    return {"downloaded": done, "skipped": skipped, "failed": failed}


def rewrite(url: str, mirrors: Mirrors) -> str:
    """Use the GitHub mirror for github.com links when one is configured."""
    if url.startswith("https://github.com/") and mirrors.github != "https://github.com":
        return mirrors.github + url[len("https://github.com") :]
    return url
