#!/usr/bin/env python3
"""Пересборка tar дистрибутива PT без изменения содержимого оставляемых членов.

Копирует блоки байт-в-байт (заголовки, pax/longname-расширения, данные), поэтому
mtime, uid/gid, права и pax-атрибуты оставляемых членов не меняются.

Использование:
  rebuild.py SRC DST [--dry-run] [--exclude-prefix P]... [--exclude-exact E]... [--report FILE]
"""
import sys, os, json

BLOCK = 512


def parse_header(b):
    name = b[0:100].split(b'\0', 1)[0].decode('utf-8', 'surrogateescape')
    prefix = b[345:500].split(b'\0', 1)[0].decode('utf-8', 'surrogateescape')
    size = b[124:136]
    try:
        size = int(size.split(b'\0', 1)[0].strip() or b'0', 8)
    except ValueError:
        size = 0
    typeflag = b[156:157] or b'0'
    return name, prefix, size, typeflag


def full_name(name, prefix):
    return f'{prefix}/{name}' if prefix else name


def main():
    args = sys.argv[1:]
    if len(args) < 2:
        print(__doc__)
        return 2
    src, dst = args[0], args[1]
    dry = '--dry-run' in args
    ex_prefix, ex_exact, report = [], set(), None
    i = 2
    while i < len(args):
        if args[i] == '--exclude-prefix':
            ex_prefix.append(args[i + 1]); i += 2
        elif args[i] == '--exclude-exact':
            ex_exact.add(args[i + 1]); i += 2
        elif args[i] == '--report':
            report = args[i + 1]; i += 2
        else:
            i += 1

    def excluded(n):
        return n in ex_exact or any(n.startswith(p) for p in ex_prefix)

    out = None if dry else open(dst, 'wb')
    kept, dropped = [], []
    kept_bytes = dropped_bytes = 0
    with open(src, 'rb') as f:
        pending = []          # (raw_block, raw_data) для pax/longname
        pending_bytes = 0
        longname = None
        while True:
            hdr = f.read(BLOCK)
            if len(hdr) < BLOCK:
                break
            if hdr == b'\0' * BLOCK:
                break
            name, prefix, size, tf = parse_header(hdr)
            data = None
            if tf in (b'x', b'g', b'L', b'K'):
                data = f.read((size + BLOCK - 1) // BLOCK * BLOCK)
                pending.append((hdr, data))
                pending_bytes += BLOCK + len(data)
                if tf == b'L':
                    longname = data.split(b'\0', 1)[0].decode('utf-8', 'surrogateescape')
                continue
            eff = longname or full_name(name, prefix)
            longname = None
            n = (size + BLOCK - 1) // BLOCK * BLOCK
            if excluded(eff):
                f.seek(n, os.SEEK_CUR)
                dropped.append((eff, size)); dropped_bytes += size
            else:
                if out:
                    for h, d in pending:
                        out.write(h); out.write(d)
                    out.write(hdr)
                body_start = f.tell()
                left = n
                if out:
                    while left:
                        chunk = f.read(min(left, 8 << 20))
                        if not chunk:
                            break
                        out.write(chunk); left -= len(chunk)
                else:
                    f.seek(n, os.SEEK_CUR)
                kept.append((eff, size)); kept_bytes += size
            pending, pending_bytes = [], 0
    if out:
        out.write(b'\0' * (2 * BLOCK))
        out.close()

    res = {
        'kept_members': len(kept), 'kept_bytes': kept_bytes, 'kept_gib': round(kept_bytes / 2 ** 30, 3),
        'dropped_members': len(dropped), 'dropped_bytes': dropped_bytes, 'dropped_gib': round(dropped_bytes / 2 ** 30, 3),
        'dropped': dropped,
    }
    if report:
        with open(report, 'w', encoding='utf-8') as fh:
            json.dump(res, fh, ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in res.items() if k != 'dropped'}, ensure_ascii=False))
    for n, s in dropped:
        print(f'  вырезан {s:>12,} {n}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
