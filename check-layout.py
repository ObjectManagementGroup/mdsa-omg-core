#!/usr/bin/env python3
"""Layout checks of a finished build, called by check.sh ('make check').

    check-layout.py LATEX_LOG PDF SOURCE_DIR

Reports, as warnings (they do not fail the check):
- overfull boxes: lines, table cells or tables wider than the text, by more
  than OVERFULL_PT points (default 3), with the page and the start of the text;
  and content taller than the page, which is cut off
- text that runs into the right margin of a page (from the positions of the
  words in the PDF)
- images in SOURCE_DIR/Images that no Markdown or LaTeX file uses, and images
  used more than once
- raster images (PNG, JPEG, also inside SVG) printed with less than MIN_PPI
  pixels per inch (default 150): they may look blurry
In GitHub Actions, the warnings are also annotations.
"""
import collections, glob, os, re, subprocess, sys

OVERFULL_PT = float(os.environ.get('OVERFULL_PT', 3))
MIN_PPI = int(os.environ.get('MIN_PPI', 150))
GITHUB = os.environ.get('GITHUB_ACTIONS') == 'true'
count = collections.Counter()


def warn(kind, text, file=None):
    count[kind] += 1
    print(f'[check] WARNING {kind}: {text}')
    if GITHUB:
        where = f' file={file},' if file else ''
        print(f'::warning{where} title=make check ({kind})::{text}')


def overfull(log):
    """Overfull boxes, with the file being read and the page being built."""
    text = open(log, encoding='latin-1').read()
    seen = set()
    current, shipped = '', 0
    pos = 0
    for m in re.finditer(r'\((?:\./)*([\w+.-]+)\.tex\b|\[(\d+)(?=[\]\s<{])|Overfull \\hbox \(([\d.]+)pt too wide\) (?:in paragraph at lines (\d+)--\d+|in alignment at lines (\d+)--\d+|detected at line (\d+))\n(.*)', text):
        if m.group(1):
            current = m.group(1)
        elif m.group(2):
            shipped += 1   # a page was shipped out; this counts PDF pages
        elif m.group(3):
            pt = float(m.group(3))
            line = m.group(4) or m.group(5) or m.group(6)
            key = (current, line)
            if pt < OVERFULL_PT or key in seen:
                continue
            seen.add(key)
            sample = re.sub(r'\\[A-Z0-9]+/[\w/]+|\[\]|\s+', ' ', m.group(7)).strip()[:70]
            warn('overfull', f'{pt:.0f}pt too wide, {current}.tex line {line}, '
                 f'PDF page {shipped + 1}: "{sample}"',
                 file=current + '.md' if os.path.exists(os.path.join(SOURCE, current + '.md')) else None)


def overfull_vbox(log):
    """Content taller than the page (e.g. an unbreakable table): cut off."""
    text = open(log, encoding='latin-1').read()
    current, shipped = '', 0
    for m in re.finditer(r'\((?:\./)*([\w+.-]+)\.tex\b|\[(\d+)(?=[\]\s<{])|Overfull \\vbox \(([\d.]+)pt too high\)', text):
        if m.group(1):
            current = m.group(1)
        elif m.group(2):
            shipped += 1
        elif m.group(3) and float(m.group(3)) >= OVERFULL_PT:
            warn('too high', f'{float(m.group(3)):.0f}pt taller than the page, in {current}.tex, '
                 f'PDF page {shipped + 1}: content is cut off (a table that cannot break?)',
                 file=current + '.md' if os.path.exists(os.path.join(SOURCE, current + '.md')) else None)


def margins(pdf):
    """Words beyond the right edge of the text."""
    out = subprocess.run(['pdftotext', '-bbox-layout', pdf, '-'],
                         capture_output=True, text=True).stdout
    lines = []   # (page, xMax, text)
    for n, page in enumerate(re.findall(r'<page .*?</page>', out, re.S), 1):
        for x1, body in re.findall(r'<line xMin="[^"]*" yMin="[^"]*" xMax="([^"]*)" yMax="[^"]*">(.*?)</line>', page, re.S):
            words = re.findall(r'<word [^>]*>(.*?)</word>', body)
            lines.append((n, float(x1), ' '.join(words)))
    if not lines:
        return
    # the right edge of the text: where most full lines end
    ends = collections.Counter(round(x) for _, x, _ in lines)
    right = max(x for x, c in ends.items() if c >= len(lines) * 0.02)
    reported = set()
    for n, x, t in lines:
        if x > right + 3 and n not in reported:
            reported.add(n)
            warn('margin', f'page {n}: text {x - right:.0f}pt into the right margin: "{t[:60]}"')


def images(pdf, source):
    files = sorted(glob.glob(os.path.join(source, 'Images', '*')))
    files = [f for f in files if os.path.splitext(f)[1].lower() in ('.svg', '.png', '.jpg', '.jpeg', '.pdf')]
    texts = ''
    core = os.path.dirname(os.path.abspath(__file__))
    for f in (glob.glob(os.path.join(source, '*.md')) + glob.glob(os.path.join(source, '*.tex'))
              + glob.glob(os.path.join(core, '*.tex')) + glob.glob(os.path.join(core, '*.sty'))):
        texts += open(f, encoding='utf-8', errors='replace').read()
    for f in files:
        name = os.path.basename(f)
        base = re.escape(os.path.splitext(name)[0])
        # a figure ![...](Images/x.svg), <img src="Images/x.svg">, or LaTeX's
        # \includegraphics/\includesvg{Images/x} (links to the image are references)
        uses = len(re.findall(r'!\[[^\]]*\]\(Images/' + re.escape(name)
                              + r'|src="Images/' + re.escape(name)
                              + r'|\\include(?:graphics|svg)(?:\[[^\]]*\])?\{[^}]*Images/' + base, texts))
        if uses == 0:
            warn('image', f'Images/{name} is not used by any file')
        elif uses > 1:
            print(f'[check] note: Images/{name} is used {uses} times')
    out = subprocess.run(['pdfimages', '-list', pdf], capture_output=True, text=True).stdout
    low = collections.defaultdict(list)
    for row in out.splitlines()[2:]:
        c = row.split()
        if len(c) >= 14 and c[2] == 'image':
            page, w, h, ppi = int(c[0]), int(c[3]), int(c[4]), min(int(c[12]), int(c[13]))
            if ppi < MIN_PPI and w * h > 1000:
                low[page].append(ppi)
    for page, ppis in sorted(low.items()):
        warn('resolution', f'PDF page {page}: {len(ppis)} raster image(s) printed at '
             f'{min(ppis)} ppi, below {MIN_PPI} (may look blurry)')


if __name__ == '__main__':
    log, pdf, SOURCE = sys.argv[1:4]
    if os.path.exists(log):
        overfull(log)
        overfull_vbox(log)
    if os.path.exists(pdf):
        margins(pdf)
        images(pdf, SOURCE)
    if count:
        print('[check] layout warnings: ' + ', '.join(f'{n} {k}' for k, n in count.items()))
    else:
        print('[check] layout: no overfull boxes, nothing in the margins, all images used')
