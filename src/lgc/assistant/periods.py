def shift(label: str, k: int) -> str:
    y, m = int(label[:4]), int(label[5:7])
    i = y * 12 + m - 1 + k
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def months_between(f: str, t: str) -> int:
    return (int(t[:4]) * 12 + int(t[5:7])) - (int(f[:4]) * 12 + int(f[5:7])) + 1


def describe(f: str, t: str) -> str:
    if f == t:
        return f
    if months_between(f, t) == 3 and int(f[5:7]) % 3 == 1:
        return f"Q{(int(f[5:7]) - 1) // 3 + 1} {f[:4]} ({f} to {t})"
    return f"{f} to {t}"
