#!/usr/bin/env python3
"""Компакция tar на месте (без дополнительного места).

Читает исходный архив последовательно и пишет оставляемые члены на место уже
прочитанных (write pointer всегда не обгоняет read pointer, потому что выход
не больше входа). В конце файл обрезается до записанного объёма.

Каждый обработанный член фиксируется в журнале (путь, rp, wp, число членов),
поэтому прерванный проход можно продолжить с последней записи.
"""
import sys, os, json

BLOCK = 512


def parse_header(b):
    name = b[0:100].split(b'\0', 1)[0].decode('utf-8', 'surrogateescape')
    prefix = b[345:500].split(b'\0', 1)[0].decode('utf-8', 'surrogateescape')
    try:
        size = int(b[124:136].split(b'\0', 1)[0].strip() or b'0', 8)
    except ValueError:
        size = 0
    return name, prefix, size, (b[156:157] or b'0')


def main():
    args = sys.argv[1:]
    src = args[0]
    dry = '--dry-run' in args
    ex_prefix, ex_exact = [], set()
    i = 1
    journal_path = src + '.journal'
    while i < len(args):
        if args[i] == '--exclude-prefix':
            ex_prefix.append(args[i + 1]); i += 2
        elif args[i] == '--exclude-exact':
            ex_exact.add(args[i + 1]); i += 2
        elif args[i] == '--journal':
            journal_path = args[i + 1]; i += 2
        else:
            i += 1

    def excluded(n):
        return n in ex_exact or any(n.startswith(p) for p in ex_prefix)

    rp, wp, nkept, ndrop = 0, 0, 0, 0
    journal = open(journal_path, 'a', encoding='utf-8')
    f = open(src, 'r+b', buffering=0)
    f.seek(0, os.SEEK_END); total = f.tell()

    pending = []          # (raw_block, raw_data) для pax/longname
    longname = None
    member_start = 0
    while True:
        f.seek(rp)
        hdr = f.read(BLOCK)
        if len(hdr) < BLOCK or hdr == b'\0' * BLOCK:
            break
        name, prefix, size, tf = parse_header(hdr)
        data_blocks = (size + BLOCK - 1) // BLOCK * BLOCK
        if tf in (b'x', b'g', b'L', b'K'):
            f.seek(rp + BLOCK)
            data = f.read(data_blocks)
            pending.append((hdr, data))
            if tf == b'L':
                longname = data.split(b'\0', 1)[0].decode('utf-8', 'surrogateescape')
            rp += BLOCK + data_blocks
            continue
        eff = longname or (f'{prefix}/{name}' if prefix else name)
        longname = None
        drop = excluded(eff)
        if drop:
            rp += BLOCK + data_blocks
            ndrop += 1
        elif dry:
            wp += sum(len(h) + len(d) for h, d in pending) + BLOCK + data_blocks
            rp += BLOCK + data_blocks
            nkept += 1
        elif wp == rp:
            # смещения совпадают — переписывать нечего, копия тождественна
            rp += BLOCK + data_blocks
            wp = rp
            nkept += 1
        else:
            f.seek(wp)
            for h, d in pending:
                f.write(h); f.write(d); wp += len(h) + len(d)
            f.write(hdr); wp += BLOCK
            left = data_blocks
            src_pos = rp + BLOCK
            while left:
                f.seek(src_pos)
                chunk = f.read(min(left, 8 << 20))
                if not chunk:
                    break
                src_pos += len(chunk); left -= len(chunk)
                f.seek(wp)
                f.write(chunk); wp += len(chunk)
            rp += BLOCK + data_blocks
            nkept += 1
        pending = []
        journal.write(json.dumps({'rp': rp, 'wp': wp, 'kept': nkept, 'dropped': ndrop,
                                  'last': eff}, ensure_ascii=False) + '\n')
        journal.flush()
        if dry and nkept % 200 == 0:
            print(f'  …{nkept} оставлено, rp={rp}', flush=True)
    if not dry:
        f.seek(wp)
        f.write(b'\0' * (2 * BLOCK)); wp += 2 * BLOCK
        f.flush()
        f.truncate(wp)
    f.close()
    journal.write(json.dumps({'done': True, 'rp': rp, 'wp': wp, 'kept': nkept,
                              'dropped': ndrop, 'orig_size': total}) + '\n')
    journal.close()
    print(json.dumps({'mode': 'dry' if dry else 'write', 'kept': nkept, 'dropped': ndrop,
                      'read_end': rp, 'write_end': wp, 'orig_size': total,
                      'new_gib': round(wp / 2 ** 30, 3)}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
