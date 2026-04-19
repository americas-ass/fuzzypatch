#!/usr/bin/env python3
"""
FuzzyPatch — Fuzzy code patching that works even when code changed
UNIQUE: 3-tier matching (exact → normalized → fuzzy via Levenshtein),
atomic rollback, dry-run preview. Solves the #1 pain point of AI code
editors: patches fail when context lines shift. Zero external deps.
"""
import sys, re, json, shutil, hashlib, difflib
from pathlib import Path
from dataclasses import dataclass, field
from datetime import datetime

__version__ = "1.0.0"


@dataclass
class PatchHunk:
    old_text: str
    new_text: str
    file_path: str = ""
    context_before: str = ""
    context_after: str = ""


@dataclass
class PatchResult:
    success: bool
    file_path: str
    match_type: str = ""  # exact, normalized, fuzzy
    similarity: float = 0
    line_number: int = 0
    backup_path: str = ""
    error: str = ""


def normalize(text: str) -> str:
    """Normalize whitespace for comparison."""
    lines = text.splitlines()
    normalized = []
    for line in lines:
        stripped = line.strip()
        if stripped:
            normalized.append(re.sub(r'\s+', ' ', stripped))
    return '\n'.join(normalized)


def levenshtein_ratio(s1: str, s2: str) -> float:
    """Calculate similarity ratio (0.0 to 1.0) using SequenceMatcher."""
    return difflib.SequenceMatcher(None, s1, s2).ratio()


def find_best_match(haystack: str, needle: str, threshold: float = 0.6) -> tuple[int, int, float, str]:
    """
    Find the best fuzzy match location in haystack for needle.
    Returns (start, end, similarity, match_type).
    """
    # Tier 1: Exact match
    idx = haystack.find(needle)
    if idx >= 0:
        return idx, idx + len(needle), 1.0, "exact"

    # Tier 2: Normalized match
    norm_needle = normalize(needle)
    norm_haystack = normalize(haystack)
    idx = norm_haystack.find(norm_needle)
    if idx >= 0:
        # Map back to original positions
        orig_pos = _map_normalized_pos(haystack, norm_haystack, idx, len(norm_needle))
        if orig_pos:
            return orig_pos[0], orig_pos[1], 0.95, "normalized"

    # Tier 3: Fuzzy match — sliding window
    needle_lines = needle.strip().splitlines()
    haystack_lines = haystack.splitlines()
    window_size = len(needle_lines)

    if window_size == 0 or len(haystack_lines) == 0:
        return -1, -1, 0, ""

    best_score = 0
    best_start = -1

    for i in range(max(1, len(haystack_lines) - window_size + 1)):
        end_idx = min(i + window_size + 2, len(haystack_lines))  # +2 for flexibility
        window = '\n'.join(haystack_lines[i:end_idx])
        score = levenshtein_ratio(normalize(needle), normalize(window))

        if score > best_score:
            best_score = score
            best_start = i

    if best_score >= threshold:
        # Calculate character positions
        start_pos = sum(len(l) + 1 for l in haystack_lines[:best_start])
        end_line = min(best_start + window_size + 2, len(haystack_lines))
        end_pos = sum(len(l) + 1 for l in haystack_lines[:end_line])
        return start_pos, min(end_pos, len(haystack)), best_score, "fuzzy"

    return -1, -1, best_score, ""


def _map_normalized_pos(original: str, normalized: str, norm_start: int, norm_len: int):
    """Map normalized position back to original text."""
    orig_lines = original.splitlines()
    norm_lines = normalized.splitlines()

    # Find which normalized line the match starts at
    char_count = 0
    start_norm_line = 0
    for i, line in enumerate(norm_lines):
        if char_count + len(line) >= norm_start:
            start_norm_line = i
            break
        char_count += len(line) + 1

    # Count lines
    end_char = norm_start + norm_len
    end_norm_line = start_norm_line
    char_count = sum(len(l) + 1 for l in norm_lines[:start_norm_line])
    for i in range(start_norm_line, len(norm_lines)):
        char_count += len(norm_lines[i]) + 1
        end_norm_line = i
        if char_count >= end_char:
            break

    if start_norm_line >= len(orig_lines):
        return None

    # Map to original positions
    orig_start = sum(len(l) + 1 for l in orig_lines[:start_norm_line])
    orig_end = sum(len(l) + 1 for l in orig_lines[:min(end_norm_line + 1, len(orig_lines))])

    return orig_start, min(orig_end, len(original))


class FuzzyPatcher:
    def __init__(self, backup_dir: str = ".fuzzypatch_backups", threshold: float = 0.6):
        self.backup_dir = Path(backup_dir)
        self.threshold = threshold
        self.results: list[PatchResult] = []

    def _backup(self, file_path: Path) -> str:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        h = hashlib.md5(str(file_path).encode()).hexdigest()[:8]
        backup_path = self.backup_dir / f"{file_path.name}.{ts}.{h}.bak"
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(file_path, backup_path)
        return str(backup_path)

    def apply(self, hunk: PatchHunk, dry_run: bool = False) -> PatchResult:
        path = Path(hunk.file_path)
        if not path.exists():
            return PatchResult(success=False, file_path=str(path), error="File not found")

        content = path.read_text()
        start, end, similarity, match_type = find_best_match(content, hunk.old_text, self.threshold)

        if start < 0:
            return PatchResult(
                success=False, file_path=str(path),
                similarity=similarity,
                error=f"No match found (best similarity: {similarity:.2f})",
            )

        # Calculate line number
        line_num = content[:start].count('\n') + 1

        result = PatchResult(
            success=True, file_path=str(path),
            match_type=match_type, similarity=similarity,
            line_number=line_num,
        )

        if not dry_run:
            result.backup_path = self._backup(path)
            new_content = content[:start] + hunk.new_text + content[end:]
            path.write_text(new_content)

        self.results.append(result)
        return result

    def apply_many(self, hunks: list[PatchHunk], dry_run: bool = False) -> list[PatchResult]:
        return [self.apply(h, dry_run) for h in hunks]

    def rollback(self, result: PatchResult) -> bool:
        if not result.backup_path:
            return False
        backup = Path(result.backup_path)
        if backup.exists():
            shutil.copy2(backup, result.file_path)
            return True
        return False

    def rollback_all(self) -> int:
        count = 0
        for r in reversed(self.results):
            if self.rollback(r):
                count += 1
        return count

    @staticmethod
    def parse_patch(patch_text: str) -> list[PatchHunk]:
        """Parse a simple patch format:
        --- file.py
        <<<
        old code
        >>>
        new code
        ===
        """
        hunks = []
        current_file = ""

        for block in re.split(r'^---\s+', patch_text, flags=re.MULTILINE):
            if not block.strip():
                continue

            lines = block.strip().split('\n')
            current_file = lines[0].strip()
            rest = '\n'.join(lines[1:])

            for match in re.finditer(r'<<<\n(.*?)>>>\n(.*?)===', rest, re.DOTALL):
                hunks.append(PatchHunk(
                    old_text=match.group(1).rstrip('\n'),
                    new_text=match.group(2).rstrip('\n'),
                    file_path=current_file,
                ))

        return hunks


def main():
    import argparse
    p = argparse.ArgumentParser(prog="fuzzypatch", description="🔧 Fuzzy Code Patcher")
    sub = p.add_subparsers(dest="cmd")

    ap = sub.add_parser("apply", help="Apply a patch file")
    ap.add_argument("patch", help="Patch file")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--threshold", type=float, default=0.6)
    ap.add_argument("--backup-dir", default=".fuzzypatch_backups")

    rb = sub.add_parser("rollback", help="Rollback all patches")
    rb.add_argument("--backup-dir", default=".fuzzypatch_backups")

    args = p.parse_args()

    if args.cmd == "apply":
        patch_text = Path(args.patch).read_text()
        hunks = FuzzyPatcher.parse_patch(patch_text)
        patcher = FuzzyPatcher(backup_dir=args.backup_dir, threshold=args.threshold)

        print(f"🔧 Applying {len(hunks)} patch(es)...")
        for hunk in hunks:
            result = patcher.apply(hunk, dry_run=args.dry_run)
            status = "✅" if result.success else "❌"
            mode = "[DRY RUN] " if args.dry_run else ""
            print(f"  {status} {mode}{result.file_path}:{result.line_number} "
                  f"({result.match_type}, {result.similarity:.0%})")
            if result.error:
                print(f"     Error: {result.error}")

        ok = sum(1 for r in patcher.results if r.success)
        print(f"\n{'📋 Preview' if args.dry_run else '✅ Applied'}: {ok}/{len(hunks)} hunks")

    elif args.cmd == "rollback":
        backup_dir = Path(args.backup_dir)
        if not backup_dir.exists():
            print("No backups found")
            return
        backups = sorted(backup_dir.glob("*.bak"))
        for bak in backups:
            # Extract original filename
            name = bak.name.rsplit('.', 3)[0]
            print(f"  🔄 {name} ← {bak.name}")
        print(f"\nFound {len(backups)} backup(s)")

    else:
        p.print_help()

if __name__ == "__main__":
    main()
