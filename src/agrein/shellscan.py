"""Lexical scan of a shell command for the commands it would run.

The hooks tokenize a command to find delegation (``codex exec``, ``claude -p``, ``agr ...``).
Tokenizing the raw text is not enough: a heredoc body, a comment, a quoted string, and the inside
of ``${...}`` or ``$[...]`` hold text that is *not* commands, while ``$(...)``, backticks, and
``<(...)`` hold commands that are not at the top level. :func:`scan_shell` separates the two.

Three properties are guaranteed:

* **Single pass, linear time.** One explicit stack of open constructs replaces recursion, so
  nesting depth costs memory, not stack, and each character is read by exactly one frame.
* **An unterminated construct is plain text.** When the end of input arrives with constructs
  still open, each open opener is recorded and the scan restarts with those openers treated as
  literal ``$``. A recorded opener is never retried, so every restart makes progress and the
  total work stays bounded; a fuel budget turns the remaining pathological inputs into
  :class:`ScanBudgetExceeded`, which the caller must treat as "cannot prove this is safe".
* **Conservative.** Wherever real shells disagree (``sh`` is often dash, which has no ``$[`` or
  ``$'...'``), the caller scans both dialects. Where a construct could hide a command, the
  command is reported.

Output text is *neutralized*: each nested construct is replaced by an inert word so the command
tokenizer sees only words and operators of the level it is scanning.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
import shlex

__all__ = ["EXPANSION_WORDS", "ScanBudgetExceeded", "ShellScan", "scan_shell"]

# The inert words that stand for an expansion, a substitution, and a backtick substitution in
# neutralized text. Each may expand to nothing, so a command name may follow one.
EXPANSION_WORDS = frozenset({"_exp_", "_sub_", "_bt_"})

# A scan may read each byte a small constant number of times (one pass, plus restarts for
# unterminated openers). Anything beyond this is adversarial and fails closed.
_FUEL_PER_BYTE = 64
_FUEL_BASE = 20_000


class ScanBudgetExceeded(Exception):
    """The command needs more scanning work than any honest command does."""


@dataclass(frozen=True)
class ShellScan:
    """Result of :func:`scan_shell`.

    ``script`` is the top-level command text. ``spans`` are the neutralized scripts of every
    ``$(...)``, ``$((...))``, and ``<(...)`` at any depth. ``raw`` are command strings that still
    need a scan of their own: backtick bodies and the default operands of expansions that stand
    where a command name would.
    """

    script: str
    spans: tuple[str, ...]
    raw: tuple[str, ...]


_CMD_RUN = re.compile(r"[^'\"`$\\#<\n()]+")
_DQ_RUN = re.compile(r"[^\\`$\"]+")
_BRACE_RUN = re.compile(r"[^\\`$\"'<>}]+")
_BRACKET_RUN = re.compile(r"[^\\`$\"'<>\[\]]+")
_BACKTICK_BODY = re.compile(r"[^`\\]*(?:\\.[^`\\]*)*`", re.S)
_ANSI_BODY = re.compile(r"[^'\\]*(?:\\.[^'\\]*)*'", re.S)
_ANSI_ESCAPE = re.compile(
    r"\\(?:x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})|([0-7]{1,3})|c(.)|(.))", re.S
)
_ANSI_SIMPLE = {
    "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r",
    "t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?",
}
_DEFAULT_OPERAND = re.compile(
    r"\$\{(?:[A-Za-z_][A-Za-z0-9_]*|[0-9]+|[@*?!#$-])(?::?[-=+?])(.*)\}\Z", re.S
)
_SIMPLE_WORD = re.compile(r"[A-Za-z0-9_./+-]+\Z")
_SUBSCRIPT_NAME = re.compile(r"(?:^|[\s;&|(])[A-Za-z_][A-Za-z0-9_]*\Z")
_SUBSCRIPT_BREAK = re.compile(r"[\s;&|()\]]")
_SUBSCRIPT_LOOKBACK = 256
_BLANK = " \t"
_COMMENT_PREV = " \t\r\n;|&("
_HEREDOC_DELIM_END = " \t\r\n;&|()<>"


def _decode_ansi_c(body: str) -> str:
    """Decode the escapes of a ``$'...'`` string body as bash does."""

    def replace(match: re.Match[str]) -> str:
        hex2, hex4, hex8, octal, control, other = match.groups()
        if hex2:
            return chr(int(hex2, 16))
        if hex4:
            return chr(int(hex4, 16))
        if hex8:
            code = int(hex8, 16)
            return chr(code) if code <= 0x10FFFF else match.group()
        if octal:
            return chr(int(octal, 8) & 0xFF)
        if control:
            return chr(ord(control) & 0x1F)
        return _ANSI_SIMPLE.get(other, "\\" + other)

    decoded = _ANSI_ESCAPE.sub(replace, body)
    nul = decoded.find("\0")
    return decoded if nul < 0 else decoded[:nul]


def _parse_heredoc_delim(text: str, start: int) -> tuple[str, bool, int] | None:
    """Parse the delimiter word after the ``<<`` at *start*; ``None`` when it is not a heredoc."""
    n = len(text)
    pos = start + 2
    strip_tabs = False
    if pos < n and text[pos] == "-":
        strip_tabs = True
        pos += 1
    while pos < n and text[pos] in _BLANK:
        pos += 1
    if pos >= n or text[pos] in _HEREDOC_DELIM_END:
        return None
    delim: list[str] = []
    in_single = False
    in_double = False
    while pos < n:
        ch = text[pos]
        if in_single:
            if ch == "'":
                in_single = False
            else:
                delim.append(ch)
            pos += 1
            continue
        if in_double:
            if ch == "\\" and pos + 1 < n:
                nxt = text[pos + 1]
                if nxt in '$`"\\\n':
                    if nxt != "\n":
                        delim.append(nxt)
                    pos += 2
                    continue
            if ch == '"':
                in_double = False
            else:
                delim.append(ch)
            pos += 1
            continue
        if ch in _HEREDOC_DELIM_END:
            break
        if ch == "'":
            in_single = True
            pos += 1
        elif ch == '"':
            in_double = True
            pos += 1
        elif ch == "\\" and pos + 1 < n:
            if text[pos + 1] != "\n":
                delim.append(text[pos + 1])
            pos += 2
        else:
            delim.append(ch)
            pos += 1
    if in_single or in_double or not delim:
        return None
    return "".join(delim), strip_tabs, pos


def _consume_heredocs(text: str, pos: int, pending: list[tuple[str, bool]]) -> int:
    """Skip the bodies of *pending* heredocs, which start at *pos*; return the position after them."""
    n = len(text)
    for delim, strip_tabs in pending:
        while pos < n:
            nl = text.find("\n", pos)
            if nl == -1:
                line = text[pos:]
                pos = n
            else:
                line = text[pos:nl]
                pos = nl + 1
            if line.endswith("\r"):
                line = line[:-1]
            if (line.lstrip("\t") if strip_tabs else line) == delim:
                break
    pending.clear()
    return pos


def _at_command_position(out: list[str]) -> bool:
    """Whether nothing but blanks stands between the last command separator and the end of *out*."""
    for item in reversed(out):
        stripped = item.rstrip(_BLANK)
        if stripped:
            return stripped[-1] in ";&|("
    return True


class _Cmd:
    """Command text: the top level, or the inside of ``$(...)``, ``$((...))``, or ``<(...)``."""

    __slots__ = ("kind", "pos", "start", "out", "pending", "depth", "arith", "dq", "top")

    def __init__(self, kind: str, pos: int, start: int) -> None:
        self.kind = kind
        self.pos = pos
        self.start = start
        self.out: list[str] = []
        self.pending: list[tuple[str, bool]] = []
        self.depth = 1
        self.arith = 0
        self.dq = False
        self.top = kind == "top"


class _Word:
    """The inside of ``${...}`` or ``$[...]``: one word, in which quotes nest but operators do not."""

    __slots__ = ("kind", "pos", "q", "quoted", "brackets", "closer", "run")

    def __init__(self, kind: str, pos: int, q: bool) -> None:
        self.kind = kind
        self.pos = pos
        self.q = q  # the expansion itself stands inside a double-quoted string
        self.quoted = False  # inside a double-quoted string nested in the expansion
        self.brackets = 0
        self.closer = "}" if kind == "brace" else "]"
        self.run = _BRACE_RUN if kind == "brace" else _BRACKET_RUN


class _Scanner:
    def __init__(self, text: str, posix: bool) -> None:
        self.text = text
        self.posix = posix
        self.fuel = _FUEL_PER_BYTE * len(text) + _FUEL_BASE
        # Openers known not to terminate, as (kind, position, in-double-quotes).
        self.dead: set[tuple[str, int, bool]] = set()

    def scan(self) -> ShellScan:
        while True:
            result = self._pass()
            if isinstance(result, ShellScan):
                return result
            self.dead.update(result)

    def _dollar(self, i: int) -> tuple[str, int] | None:
        """Classify the ``$`` at *i* as ``(kind, end of opener)``, or ``None`` when it opens nothing."""
        text = self.text
        j = i + 1
        while text.startswith("\\\n", j):  # a line continuation may split ``$`` from its opener
            j += 2
        c = text[j : j + 1]
        if c == "(":
            return ("arith", j + 2) if text.startswith("(", j + 1) else ("sub", j + 1)
        if c == "{":
            if text[j + 1 : j + 2] in ("", " ", "\t", "\r", "\n", "|"):  # ``${ cmd; }`` is a block
                return None
            return "brace", j + 1
        if c == "[":
            return None if self.posix else ("bracket", j + 1)
        if c == "$":
            return "pid", j + 1
        if c == "'":
            return None if self.posix else ("ansi", j + 1)
        return None

    def _open(self, kind: str, pos: int, end: int, q: bool) -> _Cmd | _Word | None:
        """A new frame for the construct at *pos*, or ``None`` when it is known not to terminate."""
        if kind in ("brace", "bracket"):
            if (kind, pos, q) in self.dead:
                return None
            return _Word(kind, pos, q)
        if (kind, pos, False) in self.dead:
            return None
        frame = _Cmd(kind, pos, end)
        if kind == "arith":
            frame.depth = 2
            frame.arith = 2
            frame.out.append("((")
        return frame

    def _in_subscript(self, i: int) -> bool:
        """Whether the ``<<`` at *i* lies inside the subscript of ``name[...]``, which is arithmetic."""
        text = self.text
        low = max(0, i - _SUBSCRIPT_LOOKBACK)
        bracket = text.rfind("[", low, i)
        if bracket < 0 or _SUBSCRIPT_BREAK.search(text, bracket + 1, i):
            return False
        return _SUBSCRIPT_NAME.search(text[low:bracket]) is not None

    def _pass(self) -> ShellScan | list[tuple[str, int, bool]]:
        """Scan once. Returns the result, or the keys of the openers left unterminated at the end."""
        text = self.text
        n = len(text)
        posix = self.posix
        top = _Cmd("top", 0, 0)
        stack: list[_Cmd | _Word] = [top]
        spans: list[str] = []
        raw: list[str] = []
        fuel = self.fuel
        i = 0
        while True:
            fuel -= 1
            if fuel < 0:
                raise ScanBudgetExceeded
            f = stack[-1]
            if i >= n:
                if len(stack) == 1:
                    break
                self.fuel = fuel
                return [(g.kind, g.pos, g.q if isinstance(g, _Word) else False) for g in stack[1:]]

            if isinstance(f, _Word):
                m = f.run.match(text, i)
                if m is not None:
                    i = m.end()
                    continue
                ch = text[i]
                if ch == "\\":
                    i += 2
                elif ch == "`":
                    m = _BACKTICK_BODY.match(text, i + 1)
                    if m is None:
                        i = n
                    else:
                        raw.append(text[i + 1 : m.end() - 1])
                        i = m.end()
                elif ch == "$":
                    d = self._dollar(i)
                    if d is None:
                        i += 1
                    elif d[0] == "pid":
                        i = d[1]
                    elif d[0] == "ansi":
                        if f.quoted:
                            i += 1
                        else:
                            m = _ANSI_BODY.match(text, d[1])
                            i = n if m is None else m.end()
                    else:
                        child = self._open(d[0], i, d[1], f.q or f.quoted)
                        if child is None:
                            i += 1
                        else:
                            stack.append(child)
                            i = d[1]
                elif ch == '"':
                    f.quoted = not f.quoted
                    i += 1
                elif ch == "'":
                    if f.quoted or (posix and f.q):
                        i += 1
                    else:
                        j = text.find("'", i + 1)
                        i = n if j < 0 else j + 1
                elif ch in "<>":
                    child = None
                    if not posix and not f.quoted and not f.q and text.startswith("(", i + 1):
                        child = self._open("proc", i, i + 2, False)
                    if child is None:
                        i += 1
                    else:
                        stack.append(child)
                        i += 2
                elif ch == "[":
                    if not f.quoted:
                        f.brackets += 1
                    i += 1
                elif f.quoted:
                    i += 1
                elif f.brackets:
                    f.brackets -= 1
                    i += 1
                else:
                    stack.pop()
                    end = i + 1
                    parent = stack[-1]
                    if isinstance(parent, _Cmd):
                        placeholder = "_exp_"
                        if f.kind == "brace" and not parent.dq and _at_command_position(parent.out):
                            operand = _DEFAULT_OPERAND.match(text, f.pos, end)
                            if operand is not None:
                                raw.append(operand.group(1))
                                if _SIMPLE_WORD.match(operand.group(1)):
                                    placeholder = operand.group(1)
                        parent.out.append(placeholder)
                    i = end
                continue

            out = f.out
            if f.dq:
                m = _DQ_RUN.match(text, i)
                if m is not None:
                    out.append(m.group())
                    i = m.end()
                    continue
                ch = text[i]
                if ch == '"':
                    out.append(ch)
                    f.dq = False
                    i += 1
                    continue
            else:
                m = _CMD_RUN.match(text, i)
                if m is not None:
                    out.append(m.group())
                    i = m.end()
                    continue
                ch = text[i]

            if ch == "\\":
                if text.startswith("\n", i + 1):
                    i += 2
                elif i + 1 < n:
                    out.append(text[i : i + 2])
                    i += 2
                else:
                    out.append(ch)
                    i += 1
            elif ch == "`":
                m = _BACKTICK_BODY.match(text, i + 1)
                if m is None:
                    out.append(ch)
                    i += 1
                else:
                    raw.append(text[i + 1 : m.end() - 1])
                    out.append("_bt_")
                    i = m.end()
            elif ch == "$":
                d = self._dollar(i)
                child = None
                if d is None:
                    pass
                elif d[0] == "pid":
                    out.append("$$")
                    i = d[1]
                    continue
                elif d[0] == "ansi":
                    m = None if f.dq else _ANSI_BODY.match(text, d[1])
                    if m is not None:
                        out.append(shlex.quote(_decode_ansi_c(text[d[1] : m.end() - 1])))
                        i = m.end()
                        continue
                else:
                    child = self._open(d[0], i, d[1], f.dq)
                if child is None:
                    out.append(ch)
                    i += 1
                else:
                    stack.append(child)
                    i = d[1]
            elif ch == "'":
                j = text.find("'", i + 1)
                if j >= 0:
                    out.append(text[i : j + 1])
                    i = j + 1
                else:
                    if f.top:
                        out.append(text[i:])
                    i = n
            elif ch == '"':
                out.append(ch)
                f.dq = True
                i += 1
            elif ch == "#":
                if i == f.start or text[i - 1] in _COMMENT_PREV:
                    nl = text.find("\n", i)
                    i = n if nl < 0 else nl
                else:
                    out.append(ch)
                    i += 1
            elif ch == "<":
                if text.startswith("<<<", i):
                    out.append("<<<")
                    i += 3
                elif f.arith < 2 and text.startswith("<<", i):
                    parsed = None if self._in_subscript(i) else _parse_heredoc_delim(text, i)
                    if parsed is None:
                        out.append("<<")
                        i += 2
                    else:
                        f.pending.append((parsed[0], parsed[1]))
                        out.append(" ")
                        i = parsed[2]
                else:
                    out.append(ch)
                    i += 1
            elif ch == "\n":
                out.append(" ; ")
                i += 1
                if f.pending:
                    i = _consume_heredocs(text, i, f.pending)
            elif ch == "(":
                if f.arith == 0 and text.startswith("((", i):
                    f.arith = 2
                    f.depth += 2
                    out.append("((")
                    i += 2
                else:
                    if f.arith > 0:
                        f.arith += 1
                    f.depth += 1
                    out.append(ch)
                    i += 1
            else:  # ")"
                if f.arith > 0:
                    f.arith -= 1
                    if f.arith == 1 and (i + 1 >= n or text[i + 1] != ")"):
                        f.arith = 0
                if f.top:
                    out.append(ch)
                    i += 1
                    continue
                f.depth -= 1
                if f.depth:
                    out.append(ch)
                    i += 1
                    continue
                if f.kind == "arith":
                    out.append(ch)
                spans.append("".join(out))
                stack.pop()
                parent = stack[-1]
                if isinstance(parent, _Cmd):
                    parent.out.append("_sub_")
                i += 1
        self.fuel = fuel
        return ShellScan("".join(top.out), tuple(spans), tuple(b for b in raw if b.strip()))


def scan_shell(command: str, *, posix: bool = False) -> ShellScan:
    """Scan *command* as bash, or with *posix* as dash does.

    Raises :class:`ScanBudgetExceeded` when the command is too adversarial to scan within budget.
    """
    return _Scanner(command, posix).scan()
