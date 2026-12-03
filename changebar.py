#!/usr/bin/env python3
"""Change bar version: latexdiff between two revisions, every change
attributed to the issue of the commit that made it.

    changebar.py SOURCE FROM TO WORKDIR OUTDIR [--build CMD]

SOURCE is a git repository, FROM and TO revisions (TO empty: the working tree,
with changes not yet committed). The LaTeX of FROM, of every commit from FROM
to TO (first parent) and of TO is built with CMD ({source} and {build} are
replaced by the directories; without --build, the sources are the LaTeX), all
with the same tools, so that only changes of the sources show.

- The document: latexdiff of the LaTeX of FROM and TO, file by file (every
  .tex file without \\documentclass; an \\input or \\subimport of a deleted
  file is kept, so its deletion shows), with tables, images and deleted
  tables made to work (see table(), deleted_table()).
- The attribution: the LaTeX of every commit is compared word by word with
  that of its parent. Each word of TO knows the commit that added it, each
  word of FROM the commit that deleted it. Each change marked by latexdiff
  gets the issues of the commits of its words.
- The notation, as in Manfred Koethe's OMG specifications (MEF, PSUM): added
  text blue, deleted text red and struck through, a change bar, and in the
  margin the resolution id of each change, the issue key numbered per issue
  (DMN18-23.1, DMN18-23.2, ...), blue after an addition (\\omgadd), red after
  a deletion (\\omgdel). The table of changes ("Locations of Applied Issue
  Resolutions") has a row per issue and a row per resolution, linked to it;
  "(with change markup)" in the footer links back to the table.

The issue of a commit is the Jira key at the start of its message,
"DMN18-23: Fix the result type of floor" (several: "DMN18-23, DMN18-24: ...").
Commits without a key are reported and listed under their short hash, marked
"no issue"; the working tree as "uncommitted".

Writes OUTDIR: the LaTeX of TO with the changes marked, changebar.tex (the
notation and the table of changes, \\omgchangestable), and the files of FROM
that TO no longer has (images of deleted figures).
"""
import argparse, difflib, fnmatch, hashlib, os, re, shutil, subprocess, sys

JIRA = 'https://issues.omg.org/browse/'
KEY = re.compile(r'^((?:[A-Z][A-Z0-9]*-\d+)(?:\s*,\s*[A-Z][A-Z0-9]*-\d+)*)\s*:?\s*(.*)')
TOKEN = re.compile(r'\\[A-Za-z@]+\*?|\\.|[^\W_]+|\S')


def git(src, *args, text=True):
    return subprocess.run(['git', '-c', 'safe.directory=*', '-C', src] + list(args),
                          capture_output=True, text=text, check=True).stdout


def tex(s):
    s = s.replace('\\', '\x00')
    s = re.sub(r'([&%$#_{}])', r'\\\1', s)
    return s.replace('\x00', r'\textbackslash{}').replace('~', r'\textasciitilde{}').replace('^', r'\textasciicircum{}')


# ---------------------------------------------------------------- revisions

def revisions(src, frm, to):
    """[(name, git revision or None for the working tree, issue keys, subject)]"""
    revs = [('base', frm, [], '')]
    end = to or 'HEAD'
    for c in git(src, 'rev-list', '--reverse', '--first-parent', f'{frm}..{end}').split():
        subject = git(src, 'log', '-1', '--format=%s', c).strip()
        m = KEY.match(subject)
        # a commit without an issue key is listed under its short hash
        keys = re.split(r'\s*,\s*', m.group(1)) if m else [c[:7]]
        revs.append((c[:9], c, keys, m.group(2) if m else subject))
    if not to and git(src, 'status', '--porcelain', '--untracked-files=no').strip():
        revs.append(('uncommitted', None, ['uncommitted'], 'changes not yet committed'))
    return revs


def is_content(path, patterns):
    """Whether a path is content: the last pattern that matches decides; a
    pattern starting with ! excludes; one without / matches files at the top"""
    result = False
    for pattern in patterns:
        negate = pattern.startswith('!')
        pattern = pattern.lstrip('!')
        if '/' not in pattern and '/' in path:
            continue
        if fnmatch.fnmatchcase(path, pattern):
            result = not negate
    return result


def check_commits(src, revs, content, project, title):
    """The commit rules: a commit that changes content starts with the key of
    its issue (of the project, if given), one that changes only other files
    (CI, tools, documentation) has no key, and none does both; the title of a
    pull request that changes content starts with a key"""
    key_re = re.compile((re.escape(project) if project else r'[A-Z][A-Z0-9]*') + r'-\d+$')
    problems, any_content = [], False
    for name, rev, keys, subject in revs[1:]:
        if not rev:
            continue
        message = git(src, 'log', '-1', '--format=%s', rev)
        m = KEY.match(message)
        keyed = bool(m)
        files = git(src, 'diff-tree', '--no-commit-id', '--name-only', '-r', '--root', rev).split('\n')
        files = [f for f in files if f]
        if content:
            changed = [f for f in files if is_content(f, content)]
            others = [f for f in files if not is_content(f, content)]
        else:
            changed, others = files, []
        any_content = any_content or bool(changed)
        if changed and others:
            problems.append(f'commit changes content and other files, split it: {name} {subject} '
                            f'(content: {", ".join(changed[:3])}; other: {", ".join(others[:3])})')
        elif changed and not keyed:
            problems.append(f'commit changes content without an issue key: {name} {subject}')
        elif not changed and keyed:
            problems.append(f'commit has an issue key but changes no content: {name} {subject}')
        if keyed:
            for k in re.split(r'\s*,\s*', m.group(1)):
                if not key_re.match(k):
                    problems.append(f'issue key {k} is not of project {project}: {name} {subject}')
    if title and any_content and not KEY.match(title):
        problems.append(f'the pull request changes content; its title (the message of the squash '
                        f'commit) must start with the issue key: "{title}"')
    return problems


def export(src, rev, dest):
    os.makedirs(dest)
    if rev is None:
        files = git(src, 'ls-files', '-z').split('\0')
        for f in filter(None, files):
            if os.path.isfile(os.path.join(src, f)):
                os.makedirs(os.path.dirname(os.path.join(dest, f)), exist_ok=True)
                shutil.copy2(os.path.join(src, f), os.path.join(dest, f))
    else:
        tar = git(src, 'archive', rev, text=False)
        subprocess.run(['tar', '-x', '-C', dest], input=tar, check=True)


def fingerprint():
    """Of the core (this directory): LaTeX built with another core is not reused"""
    h = hashlib.sha1()
    core = os.path.dirname(os.path.abspath(__file__))
    for f in sorted(os.listdir(core)):
        p = os.path.join(core, f)
        if os.path.isfile(p) and f.endswith(('.lua', '.mk', '.tex', '.sty', '.yaml', '.latex', '.bib', '.cls')):
            h.update(f.encode() + open(p, 'rb').read())
    return h.hexdigest()[:12]


def build(src, revs, work, cmd, strict=False):
    """The LaTeX directory of each revision. Commits are built once (in WORK,
    per commit and version of the core); the working tree every time. A commit
    between FROM and TO that does not build is skipped: its changes count as
    changes of the next commit that builds, with the issues of both."""
    dirs, kept, skipped = [], [], []
    work = os.path.join(work, fingerprint())
    for k, (name, rev, keys, subject) in enumerate(revs):
        commit = git(src, 'rev-parse', rev + '^{commit}').strip() if rev else None
        tag = commit or 'worktree'
        s, b = os.path.join(work, 'src', tag), os.path.join(work, 'build', tag)
        out = b if cmd else s
        if not (commit and os.path.exists(os.path.join(out, '.complete'))):
            for d in (s, b):
                if os.path.exists(d):
                    shutil.rmtree(d)
            export(src, rev, s)
            if cmd:
                os.makedirs(b)
                r = subprocess.run(cmd.format(source=s, build=b), shell=True, capture_output=True, text=True)
                if r.returncode:
                    if strict or k in (0, len(revs) - 1):
                        sys.exit(f'[changebar] build of {name} failed:\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}')
                    last = (r.stderr.strip() or r.stdout.strip()).splitlines()[-1:]
                    print(f'[changebar] WARNING {name} does not build, its changes count as the next commit\'s: {last}')
                    skipped.append(keys)
                    continue
            open(os.path.join(out, '.complete'), 'w').close()
            print(f'[changebar] built {name}', flush=True)
        dirs.append(out)
        merged = [x for ks in skipped for x in ks] + list(keys)
        kept.append((name, rev, list(dict.fromkeys(merged)), subject))
        skipped = []
    return dirs, kept


def texfiles(d):
    out = set()
    for f in os.listdir(d):
        if f.endswith('.tex'):
            out.add(f)
    return out


def read(d, f):
    p = os.path.join(d, f)
    return open(p, encoding='utf-8', errors='replace').read() if os.path.exists(p) else ''


# ---------------------------------------------------------------- attribution

def toks(line):
    return TOKEN.findall(line)


def blame(versions):
    """versions: [text of FROM, of each commit, ...] of one file.
    -> (origin of each token of the last version: index of the revision that
    added it, 0 for FROM), (revision that deleted each token of FROM, or 0)"""
    base = versions[0].split('\n')
    n = 0
    lines = []                     # [(line, [(rev, base position or None)])]
    for line in base:
        t = toks(line)
        lines.append((line, [(0, n + k) for k in range(len(t))]))
        n += len(t)
    deleted = [0] * n

    def gone(origins, rev):
        for r, pos in origins:
            if pos is not None:
                deleted[pos] = rev

    for rev, text in enumerate(versions[1:], 1):
        new = text.split('\n')
        out = []
        sm = difflib.SequenceMatcher(None, [l for l, _ in lines], new, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == 'equal':
                out += lines[i1:i2]
            elif tag == 'insert':
                out += [(l, [(rev, None)] * len(toks(l))) for l in new[j1:j2]]
            elif tag == 'delete':
                for _, o in lines[i1:i2]:
                    gone(o, rev)
            else:
                # word by word within the changed lines
                ta = [t for l, _ in lines[i1:i2] for t in toks(l)]
                oa = [o for _, os_ in lines[i1:i2] for o in os_]
                tb = [toks(l) for l in new[j1:j2]]
                flat = [t for ts in tb for t in ts]
                ob = [None] * len(flat)
                sm2 = difflib.SequenceMatcher(None, ta, flat, autojunk=False)
                for t2, a1, a2, b1, b2 in sm2.get_opcodes():
                    if t2 == 'equal':
                        ob[b1:b2] = oa[a1:a2]
                    else:
                        gone(oa[a1:a2], rev)
                        ob[b1:b2] = [(rev, None)] * (b2 - b1)
                k = 0
                for l, ts in zip(new[j1:j2], tb):
                    out.append((l, ob[k:k + len(ts)]))
                    k += len(ts)
        lines = out
    final = [r for _, o in lines for r, _ in o]
    base_tokens = [t for l in base for t in toks(l)]
    final_tokens = [t for l, _ in lines for t in toks(l)]
    return base_tokens, final_tokens, final, deleted


# ---------------------------------------------------------------- tables

TBL = re.compile(r'(?m)(^\\begin\{(longtblr|talltblr|tblr)\}.*?^\\end\{\2\})', re.S)
HEAD = re.compile(r'(?:\\begin\{center\}\n)?\\begin\{(longtblr|talltblr)\}\[(.*?)\]\{\n(.*?)\}\n', re.S)
END = re.compile(r'\\end\{(longtblr|talltblr)\}(?:\n\\end\{center\})?')


def tables(text):
    """(key, head match, end match) per table; the key is the label or, for a
    table without one, its first row"""
    out = []
    for m in HEAD.finditer(text):
        e = END.search(text, m.end())
        lab = re.search(r'label=\{([^}]*)\}', m.group(2))
        first = text[m.end():text.find('\n', m.end())]
        out.append((lab.group(1) if lab and lab.group(1) != 'none' else 'row:' + first, m, e))
    return out


def same_heads(old, new, deleted_tables):
    """Old tables get the head and end of the same table in the new version
    (column widths computed anew are no change); tables that no longer exist
    become a placeholder, replaced by the red table after latexdiff"""
    ot, nt = tables(old), tables(new)
    pairs = {}
    sm = difflib.SequenceMatcher(None, [k for k, _, _ in ot], [k for k, _, _ in nt], autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        for d in range(i2 - i1):
            if tag == 'equal' or (tag == 'replace' and d < j2 - j1):
                pairs[i1 + d] = j1 + d
    parts, last = [], 0
    for i, (k, m, e) in enumerate(ot):
        if not e:
            continue
        if i in pairs:
            nm, ne = nt[pairs[i]][1], nt[pairs[i]][2]
            parts += [old[last:m.start()], nm.group(0), old[m.end():e.start()], ne.group(0)]
        else:
            deleted_tables.append(old[m.start():e.end()])
            parts += [old[last:m.start()], '\\omgdeletedtable{%d}' % (len(deleted_tables) - 1)]
        last = e.end()
    return ''.join(parts) + old[last:]


def deleted_table(t):
    """A deleted table: red, without number, list entry or label"""
    t = re.sub(r'^\\begin\{center\}\n|\n\\end\{center\}$', '', t)
    m = HEAD.match(t)
    cap = re.search(r'caption=\{(.*)\}', m.group(2))
    outer = (('caption={\\DIFdel{' + cap.group(1) + '}}, ') if cap else 'theme=omgplain, ') + 'entry=none, label=none'
    inner = m.group(3).replace('hlines,', 'hlines={red},').replace('vlines,', 'vlines={red},') + ',\n  cells={fg=red}'
    env = m.group(1)
    return ('\\begin{%s}[%s]{\n%s}\n' % (env, outer, inner)) + t[m.end():END.search(t, m.end()).start()] + '\\end{%s}' % env


# ---------------------------------------------------------------- latexdiff output

REGION = re.compile(r'\\DIF(add|del|mod)(begin|end)(FL|T)?(?![A-Za-z])')
CONTENT = re.compile(r'\\DIF(add|del)(FL)?\{')
MOVING = re.compile(r'\\(?:chapter|section|subsection|subsubsection|paragraph|subparagraph|caption)\*?(?:\[[^\]]*\])?$|caption=$')


def scan(d, deleted_tables):
    """The words of the latexdiff output with their side ('both', 'new' or
    'old') and the change region they are in; the end of each region, and
    where its annotation goes (not inside a heading or caption)."""
    words = []          # (token, side, region)
    regions = []        # [kind, insert position]
    aux = set()
    pos = 0
    for line in d.split('\n'):
        if line.rstrip().endswith('%DIFAUXCMD'):
            aux.update(range(pos, pos + len(line)))
        pos += len(line) + 1
    region = None
    stack = []          # open braces: (side or None, command before the brace)
    moving_depth = []   # positions of open braces of headings and captions
    i, n = 0, len(d)
    seg_start, seg_side = 0, None
    buf = []

    def emit(text, side):
        for t in TOKEN.findall(text):
            words.append((t, side, region))

    def side_here():
        for s, _ in reversed(stack):
            if s:
                return s
        if region is not None:
            kind = regions[region][0]
            return {'add': 'new', 'del': 'skip', 'mod': 'both'}[kind]
        return 'both'

    while i < n:
        c = d[i]
        if c == '%' and (i == 0 or d[i - 1] != '\\'):
            eol = d.find('\n', i)
            eol = n if eol < 0 else eol
            rest = d[i:eol]
            if rest.startswith('%DIFDELCMD < '):
                text = re.sub(r'%+$', '', rest[len('%DIFDELCMD < '):])
                m = re.search(r'\\omgdeletedtable\{(\d+)\}', text)
                emit(deleted_tables[int(m.group(1))] if m else text, 'old')
            elif rest.startswith('%DIF < ') and (i == 0 or d[i - 1] == '\n'):
                emit(rest[7:], 'old')
            elif rest.startswith('%DIF > ') and (i == 0 or d[i - 1] == '\n'):
                emit(rest[7:], 'new')
            i = eol
            continue
        m = REGION.match(d, i)
        if m:
            if m.group(2) == 'begin':
                regions.append([m.group(1), None])
                region = len(regions) - 1
            elif region is not None:
                # the annotation: after the region, or after the heading or
                # caption it is in
                at = m.end()
                regions[region][1] = ('after-brace', len(moving_depth)) if moving_depth else at
                region = None
            i = m.end()
            continue
        m = CONTENT.match(d, i)
        if m:
            stack.append(('new' if m.group(1) == 'add' else 'old', None))
            i = m.end()
            continue
        if c == '\\' and i + 1 < n:
            m = re.match(r'\\[A-Za-z@]+\*?|\\.', d[i:])
            tok = m.group(0)
            if i not in aux or any(s for s, _ in stack):
                s = side_here()
                if s != 'skip':
                    words.append((tok, s, region))
            i += len(tok)
            continue
        if c == '{':
            before = d[max(0, i - 80):i]
            is_moving = bool(MOVING.search(before))
            stack.append((None, 'moving' if is_moving else None))
            if is_moving:
                moving_depth.append(i)
            i += 1
            continue
        if c == '}':
            if stack:
                s, kind = stack.pop()
                if kind == 'moving':
                    moving_depth.pop()
                    # annotations waiting for the end of this heading or caption
                    for r in regions:
                        if r[1] == ('after-brace', len(moving_depth) + 1):
                            r[1] = ('after', i + 1)
            i += 1
            continue
        j = i
        while j < n and d[j] not in '%\\{}':
            j += 1
        if not (i in aux and not any(s for s, _ in stack)):
            s = side_here()
            if s != 'skip':
                emit(d[i:j], s)
        i = j
    # after a heading: also after its label
    for r in regions:
        if isinstance(r[1], tuple) and r[1][0] == 'after':
            p = r[1][1]
            m = re.compile(r'(?:\\label\{[^}]*\})?').match(d, p)
            r[1] = m.end()
        elif isinstance(r[1], tuple):
            r[1] = None
    return words, regions


def attribute(d, words, regions, base_tokens, final_tokens, final_origin, deleted):
    """The revisions of each region. latexdiff and the word diff of the
    history can disagree on what changed (latexdiff replaces "note" by
    "changed note", the word diff keeps "note"): a region without revisions
    of its own gets those of the region it is paired with (a deletion directly
    followed by an addition, or the other way round), or else those of the
    nearest words that changed."""
    revs = [set() for _ in regions]
    near = [0] * len(words)          # the revision of each word of the new version
    for side, ref, origin in (('new', final_tokens, final_origin), ('old', base_tokens, deleted)):
        idx = [i for i, (t, s, r) in enumerate(words) if s in ('both', side)]
        sm = difflib.SequenceMatcher(None, [words[i][0] for i in idx], ref, autojunk=False)
        for a, b, size in sm.get_matching_blocks():
            for k in range(size):
                t, s, r = words[idx[a + k]]
                if side == 'new':
                    near[idx[a + k]] = origin[b + k]
                if s == side and r is not None and origin[b + k]:
                    revs[r].add(origin[b + k])
    first = {}
    for i, (_, _, r) in enumerate(words):
        if r is not None:
            first.setdefault(r, i)
    for k in range(len(regions)):
        if revs[k]:
            continue
        for j in (k + 1, k - 1):
            if 0 <= j < len(regions) and revs[j] and regions[j][0] != regions[k][0]:
                revs[k] = set(revs[j])
                break
        if not revs[k] and k in first:
            i = first[k]
            for dist in range(1, 200):
                found = {near[x] for x in (i - dist, i + dist) if 0 <= x < len(words) and near[x]}
                if found:
                    revs[k] = found
                    break
    return revs


def annotate(d, regions, revs, keys_of):
    """Inserts \\omgadd{KEYS} (\\omgdel{KEYS} after a deletion) where each
    region's annotation goes: one per place (the regions of a heading or
    caption are annotated after it); a deletion directly followed by an
    addition of the same issues once"""
    places = {}
    for k, (kind, at) in enumerate(regions):
        if at is None or not revs[k]:
            continue
        keys = {key for r in revs[k] for key in keys_of[r]}
        place = places.setdefault(at, [set(), kind])
        place[0].update(keys)
        if kind != 'del':
            place[1] = kind
    order = sorted(places)
    skip = set()
    for a, b in zip(order, order[1:]):
        if places[a][1] == 'del' and places[b][1] == 'add' and places[a][0] == places[b][0] \
                and re.match(r'\s*\\DIFaddbegin', d[a:b]) and '\n\n' not in d[a:d.find('\\DIFaddbegin', a)]:
            skip.add(a)
    for at in reversed(order):
        if at not in skip:
            macro = '\\omgdel{' if places[at][1] == 'del' else '\\omgadd{'
            d = d[:at] + macro + ','.join(sorted(places[at][0])) + '}' + d[at:]
    return d


# ---------------------------------------------------------------- per file

INC = re.compile(r'\\(?:subimport\{[^}]*\}|import\{[^}]*\}|input|include|InputIfFileExists)\{([^}]*?)(?:\.tex)?\}')
IMG = r'\\includesvg(?:\[[^\]]*\])?\{[^}]*\}|\\includegraphics(?:\[[^\]]*\])?\{[^}]*\}'


def balanced(t):
    """Braces and environments of LaTeX are balanced (latexdiff can break them
    where a change reshapes a group, \\MBLOCKRIGHTBRACE)"""
    t = re.sub(r'\\lstinline(?:\[[^\]]*\])?(.).*?\1', '', t)
    t = re.sub(r'\\.', '', t)
    t = re.sub(r'%[^\n]*', '', t)
    depth = 0
    for c in t:
        depth += {'{': 1, '}': -1}.get(c, 0)
        if depth < 0:
            return False
    return depth == 0 and t.count('begin{') == t.count('end{')


def key_of(t):
    m = HEAD.search(t)
    return (m.group(2), m.group(3)) if m else None


def table(m, old_tables={}, new_tables={}):
    body = m.group(1)
    if 'DIF' not in body and '\\omgadd' not in body and '\\omgdel' not in body:
        return body
    # one margin note before the table for its changes (not in cells, which
    # tabularray typesets several times)
    keys = sorted({k for g in re.findall(r'\\omg(?:add|del)\{([^}]*)\}', body) for k in g.split(',')})
    body = re.sub(r'\\omg(?:add|del)\{[^}]*\}', '', body)
    note = ('\\omgadd{' + ','.join(keys) + '}') if keys else ''
    k = key_of(body)
    if not balanced(body) and k in old_tables and k in new_tables:
        # the marked table is broken: the old table, red, and the new one, blue
        new = new_tables[k]
        h = HEAD.search(new)
        new = new[:h.start(3)] + h.group(3) + ',\n  cells={fg=blue}' + new[h.end(3):]
        new = re.sub(r'^\\begin\{center\}\n|\n\\end\{center\}$', '', new)
        return (note + '\\cbstart\n' + deleted_table(old_tables[k]) + '\n\n' + new + '\n\\cbend')
    body = re.sub(r'\\DIF(add|del|mod)(begin|end)(FL)?(?![A-Za-z])', r'\\DIF\1\2T', body)
    # a deleted row stays a row: its cell and row separators are restored
    body = re.sub(r'%DIFDELCMD < ((?:&|\\\\|\s)+)%*\n', lambda m: m.group(1).strip() + '\n', body)
    # the region markers are not needed in tables (after the last row, one
    # would make an empty row)
    body = re.sub(r'\\DIF(add|del|mod)(begin|end)T ?', '', body)
    return note + '\\cbstart\n' + body + '\n\\cbend'


def struck(d):
    """Deleted text that \\sout can strike out: code as \\texttt (\\lstinline
    cannot be in an argument), characters that are macros (non-ASCII) in a box"""
    out, i = [], 0
    for m in re.finditer(r'\\DIFdel(?:FL)?\{', d):
        if m.start() < i:
            continue
        depth, j = 1, m.end()
        while j < len(d) and depth:
            if d[j] == '\\':
                j += 2
                continue
            depth += {'{': 1, '}': -1}.get(d[j], 0)
            j += 1
        body = d[m.end():j - 1]
        body = re.sub(r'\\passthrough\{\\lstinline(?:\[[^\]]*\])?(.)(.*?)\1\}',
                      lambda c: '\\texttt{' + tex(c.group(2)) + '}', body)
        body = re.sub(r'[^\x00-\x7f]', lambda c: '\\mbox{' + c.group(0) + '}', body)
        out += [d[i:m.end()], body, '}']
        i = j
    return ''.join(out) + d[i:]


def headings(d):
    """Change bar markers do not work in headings and captions (they move to the
    table of contents and the running heads): the bar goes around the heading"""
    out, i = [], 0
    for m in re.finditer(r'\\(?:chapter|section|subsection|subsubsection|paragraph|subparagraph|caption)\*?(?:\[[^\]]*\])?\{', d):
        line = d[d.rfind('\n', 0, m.start()) + 1:m.start()]
        if m.start() < i or re.search(r'(?<!\\)%', line):
            continue
        depth, j = 1, m.end()
        while j < len(d) and depth:
            if d[j] == '\\':
                j += 2
                continue
            if d[j] == '%':
                j = d.find('\n', j)
                continue
            depth += {'{': 1, '}': -1}.get(d[j], 0)
            j += 1
        arg = d[m.end():j - 1]
        clean = re.sub(r'\\DIF(add|del|mod)(begin|end)(FL)? ?', '', arg)
        if clean != arg:
            out += [d[i:m.start()], '\\cbstart{}', d[m.start():m.end()], clean, '}\\cbend{}']
        else:
            out.append(d[i:j])
        i = j
    return ''.join(out) + d[i:]


def diff_file(old, new, old_b, new_b, origin_info, keys_of, renamed=()):
    deleted_tables = []
    old2 = same_heads(old, new, deleted_tables)
    open('/tmp/changebar-old.tex', 'w').write(old2)
    open('/tmp/changebar-new.tex', 'w').write(new)
    # the notation is added to the main file afterwards (main())
    open('/tmp/changebar-preamble.tex', 'w').write('%\n')
    r = subprocess.run(['latexdiff', '--type=CCHANGEBAR', '--append-safecmd=passthrough',
                        '--preamble=/tmp/changebar-preamble.tex',
                        '/tmp/changebar-old.tex', '/tmp/changebar-new.tex'], capture_output=True, text=True)
    if r.returncode:
        sys.exit('[changebar] latexdiff failed: ' + r.stderr[-1000:])
    d = r.stdout
    words, regions = scan(d, deleted_tables)
    revs = attribute(d, words, regions, *origin_info)
    unattributed = sum(1 for k, x in enumerate(revs) if not x and regions[k][1] is not None)
    d = annotate(d, regions, revs, keys_of)
    d = struck(d)
    d = headings(d)
    old_tables = {key_of(old2[mm.start():ee.end()]): old2[mm.start():ee.end()] for _, mm, ee in tables(old2) if ee}
    new_tables = {key_of(new[mm.start():ee.end()]): new[mm.start():ee.end()] for _, mm, ee in tables(new) if ee}
    d = TBL.sub(lambda m: table(m, old_tables, new_tables), d)
    # images: a new one framed in blue, a deleted one shown again, smaller, framed in red
    d = re.sub(r'(?s)(\\DIFaddbegin(?:T|FL)?)(.*?)(\\DIFaddend(?:T|FL)?)',
               lambda m: m.group(1) + re.sub(IMG, lambda i: '\\omgnewimage{' + i.group(0) + '}', m.group(2)) + m.group(3), d)
    d = re.sub(r'(?m)(%DIFDELCMD < [^\n]*?(' + IMG + r')[^\n]*)$', lambda m: m.group(1) + '\n\\omgoldimage{' + m.group(2) + '}%', d)
    # deleted tables, shown again in red
    d = re.sub(r'%DIFDELCMD < \\omgdeletedtable\{(\d+)\}%*',
               lambda m: '%\n' + deleted_table(deleted_tables[int(m.group(1))]) + '\n%', d)
    # an include of a deleted file is kept, so that its deletion shows
    d = re.sub(r'(?m)%DIFDELCMD < (.*?)%*$', lambda m: (m.group(0) + '\n' + ''.join(
        i.group(0) for i in INC.finditer(m.group(1)) if not os.path.exists(f'{new_b}/{i.group(1)}.tex') and read(old_b, i.group(1) + '.tex').strip()
        and i.group(1) not in renamed))
        if INC.search(m.group(1)) else m.group(0), d)
    return d, len(regions), unattributed, set().union(*revs) if revs else set()


# ---------------------------------------------------------------- notation

PREAMBLE = r"""% Change bar version (changebar.py)
\usepackage{changebar,xcolor,etoolbox,graphicx,listings,hyperref}
\usepackage[normalem]{ulem}
\usepackage{longtable}
\definecolor{BLUE}{rgb}{0,0,1}\definecolor{RED}{rgb}{1,0,0}
\lstdefinelanguage{DIFcode}{moredelim=[il][\color{red}]{\%DIF\ <\ }, moredelim=[il][\color{blue}]{\%DIF\ >\ }}
\DeclareRobustCommand{\DIFadd}[1]{{\color{blue}#1}}
\DeclareRobustCommand{\DIFdel}[1]{{\color{red}\sout{#1}}}
\providecommand{\DIFaddbegin}{\protect\cbstart}\providecommand{\DIFaddend}{\protect\cbend}
\providecommand{\DIFdelbegin}{\protect\cbstart}\providecommand{\DIFdelend}{\protect\cbend}
\providecommand{\DIFmodbegin}{\protect\cbstart}\providecommand{\DIFmodend}{\protect\cbend}
\providecommand{\DIFaddFL}[1]{\DIFadd{#1}}\providecommand{\DIFdelFL}[1]{\DIFdel{#1}}
\providecommand{\DIFaddbeginFL}{\DIFaddbegin}\providecommand{\DIFaddendFL}{\DIFaddend}
\providecommand{\DIFdelbeginFL}{\DIFdelbegin}\providecommand{\DIFdelendFL}{\DIFdelend}
\providecommand{\DIFmodbeginFL}{\DIFmodbegin}\providecommand{\DIFmodendFL}{\DIFmodend}
\providecommand{\DIFaddbeginT}{}\providecommand{\DIFaddendT}{}\providecommand{\DIFdelbeginT}{}
\providecommand{\DIFdelendT}{}\providecommand{\DIFmodbeginT}{}\providecommand{\DIFmodendT}{}
\providecommand{\omgnewimage}[1]{\fcolorbox{blue}{white}{#1}}
\providecommand{\omgoldimage}[1]{\fcolorbox{red}{white}{\scalebox{0.5}{#1}}}
% The change markup of Manfred Koethe's OMG specifications (MEF, PSUM): the
% resolution id of each change in the margin, blue for an addition (\omgadd),
% red for a deletion (\omgdel), numbered per issue (KEY.1, KEY.2, ...) and
% linked from the table of changes; the footer links back to the table.
\usepackage{marginnote}
\makeatletter
\newcommand{\omg@note}[2]{\def\omg@ids{}\forcsvlist{\omg@step}{#2}%
  \marginnote{\raggedright\sffamily\bfseries\footnotesize\color{#1}\omg@ids}}
\newcommand{\omg@step}[1]{%
  \ifcsdef{omgn@#1}{}{\csgdef{omgn@#1}{0}}%
  \csxdef{omgn@#1}{\the\numexpr\csuse{omgn@#1}+1\relax}%
  \edef\omg@id{#1.\csuse{omgn@#1}}%
  \phantomsection\label{issue:\omg@id}%
  \edef\omg@w{\noexpand\protected@write\noexpand\@auxout{}{\string\omgaddplace{#1}{\csuse{omgn@#1}}{\noexpand\thepage}}}\omg@w
  \ifx\omg@ids\@empty\else\appto\omg@ids{\\}\fi
  \eappto\omg@ids{\noexpand\mbox{\noexpand\hyperref[issue:\omg@id]{\omg@id}}}}
% the table of changes: a row per resolution of an issue, in the order of
% their numbers, linked to it (from the aux file of the previous run)
\newcommand{\omgaddplace}[3]{\csgdef{omgpage@#1@#2}{#3}%
  \ifcsdef{omgmax@#1}{\ifnum#2>\csuse{omgmax@#1}\csgdef{omgmax@#1}{#2}\fi}{\csgdef{omgmax@#1}{#2}}}
\newcommand{\omgrowsof}[1]{\ifcsdef{omgmax@#1}{\def\omg@rows{}\omg@i=0
  \loop\advance\omg@i by 1
    \xappto\omg@rows{\noexpand\quad\noexpand\hyperref[issue:#1.\the\omg@i]{#1.\the\omg@i} &
      page \noexpand\hyperref[issue:#1.\the\omg@i]{\csuse{omgpage@#1@\the\omg@i}}\noexpand\\}%
  \ifnum\omg@i<\csuse{omgmax@#1}\repeat
  \omg@rows}{}}
\newcount\omg@i
% the change bar and the resolution ids together in the outer margin (as in
% Manfred's documents): bars in the outer margin (changebar reads this at
% shipout), close to the text, the ids next to them, within the 1in margin
\def\cb@barsplace{1}
\setlength{\changebarsep}{8pt}
\setlength{\marginparwidth}{0.7in}\setlength{\marginparsep}{14pt}
% the footer: "(with change markup)" after the document number (OMG
% template), linked to the table
\newcommand{\omgmarkuplink}{\hyperlink{omgchanges}{(with change markup)}}
\AtBeginDocument{\ifdefined\docnum\let\omg@docnum\docnum
  \def\docnum{\omg@docnum\texorpdfstring{\ \omgmarkuplink}{}}\fi}
\DeclareRobustCommand{\omgadd}[1]{\omg@note{blue}{#1}}
\DeclareRobustCommand{\omgdel}[1]{\omg@note{red}{#1}}
\makeatother
"""


def changes_table(revs, frm, to, used=None):
    """The table of changes, as in Manfred Koethe's specifications: a row per
    issue (key, linked to Jira, and the subjects of its commits), then a row
    per resolution (each place it changed), linked to it"""
    per_key = {}
    for name, rev, keys, subject in revs[1:]:
        for k in keys:
            # a commit without key (CI, tools, documentation) only if it
            # changed the document
            if used is not None and not KEY.match(k + ':') and k not in used:
                continue
            per_key.setdefault(k, [])
            if subject and subject not in per_key[k]:
                per_key[k].append(subject)
    order = lambda k: (0, re.sub(r'\d+', lambda m: m.group().zfill(6), k)) \
        if re.fullmatch(r'[A-Z][A-Z0-9]*-\d+', k) else (1, k)
    rows = []
    for key in sorted(per_key, key=order):
        if re.fullmatch(r'[A-Z][A-Z0-9]*-\d+', key):
            issue = '\\href{' + JIRA + key + '}{' + key + '}'
        elif re.fullmatch(r'[0-9a-f]{7}', key):
            issue = '\\texttt{' + key + '} (no issue)'
        else:
            issue = tex(key)
        rows.append('\\leavevmode\\hypertarget{omgissue:' + key + '}{\\textbf{' + issue + '}} & \\textbf{'
                    + tex(' / '.join(per_key[key])) + '} \\\\\n\\omgrowsof{' + key + '}\\hline')
    return ('\\newcommand{\\omgchangestable}{%\n'
            '\\ifdefined\\chapter\\chapter*{Information about Applied Issue Resolutions}\\else'
            '\\section*{Information about Applied Issue Resolutions}\\fi'
            '\\markboth{APPLIED ISSUE RESOLUTIONS}{}\\hypertarget{omgchanges}{}%\n'
            'Changes from ' + tex(frm) + ' to ' + tex(to or 'the working tree') + '. '
            'The following table lets you navigate to each change caused by issue resolutions: click '
            'on a resolution id in the left column. Added text is in blue, deleted text in red and struck '
            'through, and the margin shows the change bar and the resolution id.\\par\n'
            'Clicking on the phrase ``(with change markup)\'\' in the footer of any page brings you back '
            'to this table.\\par\\medskip\n'
            '\\begin{longtable}{|p{0.24\\textwidth}|p{0.68\\textwidth}|}\n'
            '\\caption*{\\bfseries Locations of Applied Issue Resolutions}\\\\\\hline\n'
            'Issue Id & Applied Resolution \\\\\\hline\\hline\\endfirsthead\n'
            '\\caption*{\\bfseries Locations of Applied Issue Resolutions (continued)}\\\\\\hline\n'
            'Issue Id & Applied Resolution \\\\\\hline\\hline\\endhead\n'
            + '\n'.join(rows) + '\n\\end{longtable}\\clearpage}\n')


def find_renames(d0, d1, gone, new):
    """Files of FROM that TO has under another name: the same name with another
    clause number, or the most similar new file, if at least half of the lines
    are the same (as git finds renames)"""
    out, left = {}, set(new)
    # the same name with another clause number
    stem = lambda f: re.sub(r'^[0-9]+\+?_', '', f)
    for o in sorted(gone):
        same = [n for n in left if stem(n) == stem(o) and stem(o) != o]
        if len(same) == 1:
            out[o] = same[0]
            left.discard(same[0])
    for o in sorted(set(gone) - set(out)):
        a = read(d0, o).split('\n')
        best, score = None, 0.5
        for n in sorted(left):
            r = difflib.SequenceMatcher(None, a, read(d1, n).split('\n'), autojunk=False)
            if r.real_quick_ratio() > score and r.quick_ratio() > score and r.ratio() > score:
                best, score = n, r.ratio()
        if best:
            out[o] = best
            left.discard(best)
    return out


def preamble_files(d):
    """Files read in the preamble of a main file (before \\begin{document}): not
    marked, they are taken from TO as they are"""
    found = set()

    def follow(text):
        for m in INC.finditer(text):
            f = m.group(1) + '.tex'
            if f not in found and os.path.exists(os.path.join(d, f)):
                found.add(f)
                follow(read(d, f))
    for f in texfiles(d):
        t = read(d, f)
        m = BEGIN.search(t)
        if m:
            follow(t[:m.start()])
    return found


# the start of the document body (in the main file, or in a file the main file
# reads, as the OMG template)
BEGIN = re.compile(r'(?m)^[ \t]*\\begin\{document\}')


# ---------------------------------------------------------------- main

def main():
    p = argparse.ArgumentParser()
    p.add_argument('source'); p.add_argument('frm'); p.add_argument('to'); p.add_argument('work'); p.add_argument('out')
    p.add_argument('--build', default='', help='command that builds the LaTeX of {source} into {build}')
    p.add_argument('--strict', action='store_true',
                   help='fail on the commit rules below and on a commit that does not build (the checks of a pull request)')
    p.add_argument('--content', default=os.environ.get('CHANGEBAR_CONTENT', ''),
                   help='the paths of the specification\'s content, as patterns (e.g. "*.md !README.md Images/*"): '
                        'a commit that changes content needs an issue key, one that changes nothing else has none; '
                        'empty: every commit needs a key')
    p.add_argument('--project', default=os.environ.get('CHANGEBAR_PROJECT', ''), help='the Jira project of the keys, e.g. DMN18')
    p.add_argument('--title', default=os.environ.get('CHANGEBAR_TITLE', ''),
                   help='the title of the pull request (the message of its squash commit): needs a key if content changed')
    a = p.parse_args()
    src = os.path.abspath(a.source)
    revs = revisions(src, a.frm, a.to)
    problems = check_commits(src, revs, a.content.split(), a.project, a.title)
    for problem in problems:
        print(f'[changebar] {"ERROR" if a.strict else "WARNING"} {problem}')
    if a.strict and problems:
        sys.exit('[changebar] the commit messages do not follow the rules (see the guide, Clause 15)')
    dirs, built = build(src, revs, a.work, a.build, a.strict)
    if os.path.exists(a.out):
        shutil.rmtree(a.out)
    shutil.copytree(dirs[-1], a.out)
    # files of FROM that TO no longer has (images of deleted figures)
    for root, _, files in os.walk(dirs[0]):
        for f in files:
            rel = os.path.relpath(os.path.join(root, f), dirs[0])
            if not os.path.exists(os.path.join(a.out, rel)) and not rel.endswith('.tex'):
                os.makedirs(os.path.dirname(os.path.join(a.out, rel)), exist_ok=True)
                shutil.copy2(os.path.join(root, f), os.path.join(a.out, rel))
    keys_of = [k for _, _, k, _ in built]
    total = unattributed = 0
    used = set()
    files0, files1 = texfiles(dirs[0]), texfiles(dirs[-1])
    renames = find_renames(dirs[0], dirs[-1], files0 - files1, files1 - files0)
    for o, n in renames.items():
        print(f'[changebar] renamed: {o} -> {n}')

    def renamed(text):
        """old file names (also in labels, which pandoc derives from them) as new"""
        for o, n in renames.items():
            o, n = o[:-4], n[:-4]
            text = text.replace(o, n).replace(o.lower(), n.lower())
        return text

    preamble = preamble_files(dirs[-1])
    old_of = {n: o for o, n in renames.items()}
    for f in sorted((files0 | files1) - set(renames) - preamble):
        versions = [renamed(read(d, f) or read(d, old_of.get(f, f))) for d in dirs]
        if versions[0] == versions[-1]:
            continue                   # unchanged, or changed and changed back
        base_tokens, final_tokens, final_origin, deleted = blame(versions)
        d, nr, un, rs = diff_file(versions[0], versions[-1], dirs[0], dirs[-1],
                              (base_tokens, final_tokens, final_origin, deleted), keys_of,
                              {o[:-4] for o in renames})
        open(os.path.join(a.out, f), 'w', encoding='utf-8').write(d)
        total += nr; unattributed += un; used |= rs
        print(f'[changebar] {f}: {nr} changes' + (f', {un} not attributed' if un else ''))
    # characters only old versions have, which the settings of TO may not map
    final_text = ''.join(read(dirs[-1], f) for f in files1)
    old_chars = sorted({c for f in files0 for c in read(dirs[0], f) if ord(c) > 127} - set(final_text))
    fallback = ''.join('\\ifcsname u8:\\detokenize{%s}\\endcsname\\else\\DeclareUnicodeCharacter{%04X}{\\texttt{[U+%04X]}}\\fi\n'
                       % (c, ord(c), ord(c)) for c in old_chars)
    with open(os.path.join(a.out, 'changebar.tex'), 'w', encoding='utf-8') as out:
        out.write(PREAMBLE + fallback + changes_table(revs, a.frm, a.to, {k for r in used for k in keys_of[r]}))
    # the main files: the notation before \begin{document}; the table of changes
    # where the template calls \omgchangestable, else after the table of contents
    for f in os.listdir(a.out):
        p = os.path.join(a.out, f)
        if not f.endswith('.tex'):
            continue
        t = open(p, encoding='utf-8', errors='replace').read()
        m = BEGIN.search(t)
        if not m:
            continue
        t = t[:m.start()] + '\\input{changebar.tex}\n' + t[m.start():]
        if '\\omgchangestable' not in t:
            m = re.search(r'(?m)^[ \t]*\\tableofcontents', t) or BEGIN.search(t)
            t = t[:m.end()] + '\n\\omgchangestable\n' + t[m.end():]
        open(p, 'w', encoding='utf-8').write(t)
    print(f'[changebar] {len(revs) - 1} revision(s) since {a.frm}, {total} changes, {unattributed} not attributed')


if __name__ == '__main__':
    main()
