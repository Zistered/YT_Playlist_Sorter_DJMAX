"""재생목록 제목 규칙.

템플릿 예:
{title} {button:4B|5B|6B|8B} {difficulty:NM|HD|MX|SC}[/{level}] [PERFECT PLAY【DJMAX RESPECT V】]

{title}은 차트 표기를 뺀 제목이다. 값은 A|B|C 순서대로 정렬하고,
{level}은 숫자 레벨(13 < 13.5 < 13+ < 14)이다.
구간 눈금은 {level:1~30|♪1~♪10}처럼 적는다. 왼쪽 구간이 모두 끝난 뒤 오른쪽 구간이 시작한다.
[ ] 안은 없어도 된다. 칸 사이의 공백은 띄어쓰기 수가 달라도 맞는다.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlparse


class TemplateError(ValueError):
    pass


DMRV_TEMPLATE = (
    "{title} {button:4B|5B|6B|8B} {difficulty:NM|HD|MX|SC}[/{level}] "
    "[PERFECT PLAY【DJMAX RESPECT V】]"
)
DEFAULT_SORT_ORDER = ["title", "button", "difficulty", "level"]
MISSING = (10**9,)
FIELD_ALIASES = {"song": "title"}


@dataclass
class Tier:
    prefix: str
    suffix: str
    start: int
    end: int


@dataclass
class Spec:
    kind: str
    values: list[str] = field(default_factory=list)
    tiers: list[Tier] = field(default_factory=list)
    count_symbol: str = ""


@dataclass
class Part:
    kind: str
    text: str = ""
    name: str = ""
    spec: str = ""
    optional: bool = False
    children: list["Part"] = field(default_factory=list)


@dataclass
class Block:
    kind: str
    optional: bool = False
    name: str = ""
    values: list[str] = field(default_factory=list)
    level_mode: str = "number"
    tiers: list[Tier] = field(default_factory=list)
    count_symbol: str = ""
    text: str = ""
    prefix: str = ""
    source: str = ""


@dataclass
class FieldDef:
    name: str
    kind: str
    values: list[str] = field(default_factory=list)
    tiers: list[Tier] = field(default_factory=list)
    count_symbol: str = ""


@dataclass
class CompiledRule:
    template: str
    fields: list[FieldDef]
    head: re.Pattern[str] | None
    tail: re.Pattern[str] | None
    title_position: str


@dataclass
class ParsedTitle:
    matched: bool
    displays: dict[str, str]
    keys: dict[str, tuple]


@dataclass
class SortContext:
    rule_name: str
    template: str
    sort_order: list[str]
    unmatched_position: str
    compiled: CompiledRule


def normalize_text(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip()


def natural_key(value: str) -> tuple:
    """대소문자를 무시하고 숫자는 자연 정렬한다. Song 2 < Song 10."""
    value = normalize_text(value).casefold()
    parts = re.split(r"(\d+)", value)
    return tuple((0, int(part)) if part.isdigit() else (1, part) for part in parts if part)


def normalize_field_name(name: str) -> str:
    cleaned = str(name).strip()
    return FIELD_ALIASES.get(cleaned, cleaned)


def canonical_name(name: str) -> str:
    cleaned = normalize_field_name(name)
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", cleaned):
        raise TemplateError(f"칸 이름은 영문과 숫자여야 함: {name}")
    return cleaned


def default_blocks() -> list[Block]:
    return [
        Block(kind="title", name="title"),
        Block(kind="choice", name="button", values=["4B", "5B", "6B", "8B"]),
        Block(kind="choice", name="difficulty", values=["NM", "HD", "MX", "SC"]),
        Block(
            kind="level",
            name="level",
            level_mode="number",
            prefix="/",
            optional=True,
        ),
        Block(
            kind="literal",
            text="PERFECT PLAY【DJMAX RESPECT V】",
            optional=True,
        ),
    ]


def default_sort_order(compiled: CompiledRule) -> list[str]:
    names = [item.name for item in compiled.fields]
    if "title" in names:
        names.remove("title")
        return ["title", *names]
    return names


def extract_playlist_id(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("재생목록 URL 또는 ID가 비어 있음")

    if "://" not in value:
        return value

    parsed = urlparse(value)
    playlist_id = parse_qs(parsed.query).get("list", [None])[0]
    if not playlist_id:
        raise ValueError("URL에서 list= 재생목록 ID를 찾지 못함")
    return playlist_id


def _split_affix(token: str) -> tuple[str, int, str]:
    match = re.fullmatch(r"(\D*)(\d+)(\D*)", token.strip())
    if not match:
        raise TemplateError(f"레벨 구간은 기호와 숫자로 적어야 함: {token}")
    return match.group(1), int(match.group(2)), match.group(3)


def _parse_tiers(spec: str) -> list[Tier]:
    tiers: list[Tier] = []
    for chunk in spec.split("|"):
        piece = chunk.strip()
        if "~" not in piece:
            raise TemplateError(f"레벨 구간에 ~ 가 없음: {piece}")
        left, right = piece.split("~", 1)
        left_prefix, left_start, left_suffix = _split_affix(left)
        right_prefix, right_end, right_suffix = _split_affix(right)
        if left_prefix != right_prefix or left_suffix != right_suffix:
            raise TemplateError(f"구간 양쪽의 기호가 다름: {piece}")
        if left_start > right_end:
            raise TemplateError(f"구간 시작이 끝보다 큼: {piece}")
        tiers.append(Tier(left_prefix, left_suffix, left_start, right_end))
    if not tiers:
        raise TemplateError("레벨 구간이 비어 있음")
    return tiers


def _split_values(spec: str) -> list[str]:
    values = [piece.strip() for piece in spec.split("|")]
    if any(not piece for piece in values):
        raise TemplateError(f"비어 있는 선택값이 있음: {spec}")
    return values


def interpret_spec(name: str, spec: str) -> Spec:
    """칸 종류를 스펙 문자열에서 정한다. 새 표기는 여기에 추가하면 된다."""
    if spec.startswith("count(") and spec.endswith(")"):
        symbol = spec[len("count(") : -1]
        if not symbol:
            raise TemplateError("count() 안에 세릴 기호가 없음")
        return Spec(kind="count", count_symbol=symbol)

    if "~" in spec:
        return Spec(kind="range", tiers=_parse_tiers(spec))

    if spec:
        values = _split_values(spec)
        if name == "level":
            return Spec(kind="symbols", values=values)
        return Spec(kind="enum", values=values)

    if name == "title":
        return Spec(kind="text")
    if name == "level":
        return Spec(kind="number")
    raise TemplateError(
        f"{{{name}}}은 비교할 값을 적어야 함. 자유 텍스트 칸은 {{title}}만 가능"
    )


def _parse_sequence(source: str, index: int, stop: str | None = None) -> tuple[list[Part], int]:
    parts: list[Part] = []
    buffer: list[str] = []

    def flush() -> None:
        if buffer:
            parts.append(Part(kind="literal", text="".join(buffer)))
            buffer.clear()

    while index < len(source):
        char = source[index]
        if stop is not None and char == stop:
            break
        if char == "\\" and index + 1 < len(source):
            buffer.append(source[index + 1])
            index += 2
            continue
        if stop is None and char == "]":
            raise TemplateError("짝이 없는 ] 가 있음")
        if char == "[":
            flush()
            children, index = _parse_sequence(source, index + 1, stop="]")
            if index >= len(source) or source[index] != "]":
                raise TemplateError("닫히지 않은 [ 가 있음")
            parts.append(Part(kind="group", optional=True, children=children))
            index += 1
            continue
        if char == "{":
            flush()
            end = source.find("}", index + 1)
            if end < 0:
                raise TemplateError("닫히지 않은 { 가 있음")
            body = source[index + 1 : end].strip()
            if not body:
                raise TemplateError("빈 {} 칸이 있음")
            if ":" in body:
                name, spec = body.split(":", 1)
            else:
                name, spec = body, ""
            parts.append(Part(kind="field", name=canonical_name(name), spec=spec.strip()))
            index = end + 1
            continue
        buffer.append(char)
        index += 1

    flush()
    return parts, index


def parse_parts(template: str) -> list[Part]:
    parts, index = _parse_sequence(template, 0)
    if index != len(template):
        raise TemplateError("템플릿을 끝까지 읽지 못함")
    return parts


def _boundary(pattern: str) -> str:
    return f"(?<![A-Za-z0-9])(?:{pattern})(?![A-Za-z0-9])"


def _number_pattern(tiers: list[Tier]) -> str:
    alternatives: list[str] = []
    ordered = sorted(tiers, key=lambda tier: len(tier.prefix), reverse=True)
    for tier in ordered:
        numbers = "|".join(str(number) for number in range(tier.end, tier.start - 1, -1))
        body = (
            f"{re.escape(tier.prefix)}(?:{numbers})(?:\\.\\d+)?\\+?"
            f"{re.escape(tier.suffix)}"
        )
        alternatives.append(body)
    return _boundary("(?:%s)" % "|".join(alternatives))


def _values_pattern(values: list[str]) -> str:
    ordered = sorted(values, key=len, reverse=True)
    return _boundary("|".join(re.escape(value) for value in ordered))


def _field_pattern(name: str, spec: Spec) -> str:
    if spec.kind == "text":
        return "(?P<title>.*)"
    if spec.kind == "enum" or spec.kind == "symbols":
        return f"(?P<{name}>{_values_pattern(spec.values)})"
    if spec.kind == "number":
        number = _boundary(r"\d+(?:\.\d+)?\+?")
        return f"(?P<{name}>{number})"
    if spec.kind == "range":
        return f"(?P<{name}>{_number_pattern(spec.tiers)})"
    if spec.kind == "count":
        return f"(?P<{name}>{_boundary(re.escape(spec.count_symbol) + '+')})"
    raise TemplateError(f"알 수 없는 칸 종류: {spec.kind}")


def _compile_literal(text: str) -> str:
    if text.strip() == "/":
        return r"\s*/\s*"
    pieces: list[str] = []
    index = 0
    while index < len(text):
        if text[index].isspace():
            while index < len(text) and text[index].isspace():
                index += 1
            pieces.append(r"\s*")
            continue
        end = index + 1
        while end < len(text) and not text[end].isspace():
            end += 1
        pieces.append(re.escape(text[index:end]))
        index = end
    return "".join(pieces)


def _compile_parts(parts: list[Part]) -> str:
    chunks: list[str] = []
    for index, part in enumerate(parts):
        if part.kind == "literal":
            chunks.append(_compile_literal(part.text))
            nxt = _next_part(parts, index + 1)
            prefix = _attached_prefix(part.text)
            if (
                prefix
                and prefix != "/"
                and nxt is not None
                and nxt.kind == "field"
                and _is_level_spec(nxt.name, nxt.spec)
            ):
                chunks.append(r"\s*")
            continue
        if part.kind == "group":
            inner = _compile_parts(part.children)
            chunks.append(f"(?:{inner})?" if part.optional else f"(?:{inner})")
            continue
        spec = interpret_spec(part.name, part.spec)
        if spec.kind == "text":
            raise TemplateError("{title}은 선택 칸 안에 둘 수 없음")
        chunks.append(_field_pattern(part.name, spec))
    return "".join(chunks)


def _is_text_field(part: Part) -> bool:
    if part.kind == "field":
        return interpret_spec(part.name, part.spec).kind == "text"
    if part.kind == "group":
        return any(_is_text_field(child) for child in part.children)
    return False


def _has_content(parts: list[Part]) -> bool:
    for part in parts:
        if part.kind == "field":
            return True
        if part.kind == "group":
            return True
        if part.kind == "literal" and part.text.strip():
            return True
    return False


def _split_around_title(parts: list[Part]) -> tuple[list[Part], list[Part], str]:
    head: list[Part] = []
    tail: list[Part] = []
    seen_title = False
    for part in parts:
        if _is_text_field(part):
            if part.kind != "field":
                raise TemplateError("{title}은 선택 칸 안에 둘 수 없음")
            if seen_title:
                raise TemplateError("자유 텍스트 칸은 {title} 하나만 둘 수 있음")
            seen_title = True
            continue
        if seen_title:
            tail.append(part)
        else:
            head.append(part)
    if not seen_title:
        return head, tail, "absent"
    if not _has_content(head):
        return head, tail, "start"
    if not _has_content(tail):
        return head, tail, "end"
    return head, tail, "middle"


def _collect_fields(parts: list[Part], fields: list[FieldDef], seen: set[str]) -> None:
    for part in parts:
        if part.kind == "group":
            _collect_fields(part.children, fields, seen)
            continue
        if part.kind != "field":
            continue
        if part.name in seen:
            raise TemplateError(f"같은 칸 이름이 두 번 있음: {part.name}")
        seen.add(part.name)
        spec = interpret_spec(part.name, part.spec)
        if spec.kind == "text" and any(item.kind == "text" for item in fields):
            raise TemplateError("자유 텍스트 칸은 {title} 하나만 둘 수 있음")
        fields.append(
            FieldDef(
                name=part.name,
                kind=spec.kind,
                values=list(spec.values),
                tiers=list(spec.tiers),
                count_symbol=spec.count_symbol,
            )
        )


def _compile_side(parts: list[Part]) -> re.Pattern[str] | None:
    if not _has_content(parts):
        return None
    source = _compile_parts(parts)
    if not source:
        return None
    return re.compile(source, re.IGNORECASE | re.DOTALL)


def compile_template(template: str) -> CompiledRule:
    if not str(template).strip():
        raise TemplateError("템플릿이 비어 있음")
    parts = parse_parts(template)
    fields: list[FieldDef] = []
    try:
        _collect_fields(parts, fields, set())
        head_parts, tail_parts, position = _split_around_title(parts)
        head = _compile_side(head_parts)
        tail = _compile_side(tail_parts)
    except re.error as error:
        raise TemplateError(f"템플릿을 규칙으로 바꾸지 못함: {error}") from error
    if not fields:
        raise TemplateError("템플릿에 정렬 칸이 없음")
    return CompiledRule(
        template=template,
        fields=fields,
        head=head,
        tail=tail,
        title_position=position,
    )


def _escape_literal(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace("{", "\\{")
        .replace("}", "\\}")
    )


def _render_level_body(block: Block) -> str:
    if block.level_mode == "number":
        return ""
    if block.level_mode == "range":
        if not block.tiers:
            raise TemplateError(f"{block.name} 구간에 눈금이 없음")
        return "|".join(
            f"{tier.prefix}{tier.start}{tier.suffix}~{tier.prefix}{tier.end}{tier.suffix}"
            for tier in block.tiers
        )
    if block.level_mode == "symbols":
        if not block.values:
            raise TemplateError(f"{block.name} 기호 목록이 비어 있음")
        return "|".join(block.values)
    if block.level_mode == "count":
        if not block.count_symbol:
            raise TemplateError(f"{block.name}에 셀 기호가 없음")
        return f"count({block.count_symbol})"
    raise TemplateError(f"알 수 없는 레벨 방식: {block.level_mode}")


def _render_block(block: Block) -> str:
    if block.kind == "raw":
        return block.source
    if block.kind == "title":
        return "{title}"
    if block.kind == "literal":
        if not block.text:
            raise TemplateError("글자 칸이 비어 있음")
        return _escape_literal(block.text)
    if block.kind == "choice":
        name = canonical_name(block.name)
        if not block.values:
            raise TemplateError(f"{name} 칸에 값이 없음")
        return "{" + name + ":" + "|".join(block.values) + "}"
    if block.kind == "level":
        name = canonical_name(block.name or "level")
        body = _render_level_body(block)
        token = "{" + name + "}" if not body else "{" + name + ":" + body + "}"
        return f"{block.prefix}{token}"
    raise TemplateError(f"알 수 없는 칸: {block.kind}")


def compile_blocks(blocks: list[Block]) -> str:
    if not blocks:
        raise TemplateError("규칙에 칸이 없음")
    pieces: list[str] = []
    for block in blocks:
        token = _render_block(block)
        if block.kind != "raw" and block.optional:
            token = f"[{token}]"
        glue = bool(pieces) and block.kind == "level" and block.prefix.strip() == "/"
        if pieces and not glue:
            pieces.append(" ")
        pieces.append(token)
    return "".join(pieces)


def _is_level_spec(name: str, spec: str) -> bool:
    if spec.startswith("count(") and spec.endswith(")"):
        return True
    if "~" in spec:
        return True
    return name == "level"


def _field_part_to_block(part: Part) -> Block:
    spec = interpret_spec(part.name, part.spec)
    if spec.kind == "text":
        return Block(kind="title", name="title")
    if spec.kind == "enum":
        return Block(kind="choice", name=part.name, values=list(spec.values))
    if spec.kind == "number":
        return Block(kind="level", name=part.name, level_mode="number")
    if spec.kind == "range":
        return Block(kind="level", name=part.name, level_mode="range", tiers=list(spec.tiers))
    if spec.kind == "symbols":
        return Block(kind="level", name=part.name, level_mode="symbols", values=list(spec.values))
    if spec.kind == "count":
        return Block(
            kind="level",
            name=part.name,
            level_mode="count",
            count_symbol=spec.count_symbol,
        )
    raise TemplateError(f"알 수 없는 칸 종류: {spec.kind}")


def _significant(parts: list[Part]) -> list[Part]:
    return [
        part
        for part in parts
        if not (part.kind == "literal" and part.text.strip() == "")
    ]


def _reconstruct(part: Part) -> str:
    if part.kind == "literal":
        return _escape_literal(part.text)
    if part.kind == "field":
        if part.spec:
            return "{" + part.name + ":" + part.spec + "}"
        return "{" + part.name + "}"
    inner = "".join(_reconstruct(child) for child in part.children)
    if part.optional:
        return f"[{inner}]"
    return inner


def _attached_prefix(text: str) -> str | None:
    """필드에 붙여 쓴 앞글자만 레벨 접두로 본다. 띄어쓴 글자 칸은 그대로 둔다."""
    if text.strip() == "/":
        return "/"
    core = text.lstrip()
    if not core or any(char.isspace() for char in core):
        return None
    return core


def _next_part(parts: list[Part], start: int) -> Part | None:
    for part in parts[start:]:
        if part.kind == "literal" and part.text.strip() == "":
            continue
        return part
    return None


def _parts_to_blocks(parts: list[Part]) -> list[Block]:
    blocks: list[Block] = []
    index = 0
    while index < len(parts):
        part = parts[index]
        index += 1
        if part.kind == "literal" and part.text.strip() == "":
            continue
        if part.kind == "literal":
            nxt = _next_part(parts, index)
            prefix = _attached_prefix(part.text)
            if (
                prefix is not None
                and nxt is not None
                and nxt.kind == "field"
                and _is_level_spec(nxt.name, nxt.spec)
            ):
                while index < len(parts) and parts[index] is not nxt:
                    index += 1
                index += 1
                block = _field_part_to_block(nxt)
                block.prefix = prefix
                blocks.append(block)
                continue
            blocks.append(Block(kind="literal", text=part.text.strip()))
            continue
        if part.kind == "field":
            blocks.append(_field_part_to_block(part))
        elif part.kind == "group":
            blocks.extend(_group_to_blocks(part))
    return blocks


def _group_to_blocks(part: Part) -> list[Block]:
    inner = _parts_to_blocks(part.children)
    if not part.optional:
        return inner
    if len(inner) == 1:
        inner[0].optional = True
        return inner
    return [Block(kind="raw", source=_reconstruct(part))]


def template_to_blocks(template: str) -> list[Block]:
    blocks = _parts_to_blocks(parse_parts(template))
    if not blocks:
        raise TemplateError("규칙에 칸이 없음")
    return blocks


def _numeric_key(number_text: str, plus: bool) -> tuple:
    major_text = number_text.split(".", 1)[0]
    major = int(major_text)
    if plus:
        return (major, 2, 0.0)
    if "." in number_text:
        return (major, 1, float(number_text) - major)
    return (major, 0, 0.0)


def _level_pieces(token: str, field: FieldDef) -> tuple[str, str, str, bool] | None:
    if field.kind == "number":
        match = re.fullmatch(r"(\d+(?:\.\d+)?)(\+)?", token)
        if not match:
            return None
        return "", match.group(1), "", bool(match.group(2))

    if field.kind != "range":
        return None

    for tier in sorted(field.tiers, key=lambda item: len(item.prefix), reverse=True):
        if tier.prefix and not token.startswith(tier.prefix):
            continue
        if tier.suffix and not token.endswith(tier.suffix):
            continue
        core = token[len(tier.prefix) : len(token) - len(tier.suffix) if tier.suffix else len(token)]
        match = re.fullmatch(r"(\d+(?:\.\d+)?)(\+)?", core)
        if not match:
            continue
        major = int(match.group(1).split(".", 1)[0])
        if tier.start <= major <= tier.end:
            return tier.prefix, match.group(1), tier.suffix, bool(match.group(2))
    return None


def _field_key(field: FieldDef, raw: str | None) -> tuple:
    if raw is None or raw == "":
        return MISSING
    if field.kind == "text":
        return (0, natural_key(raw))
    if field.kind in ("enum", "symbols"):
        folded = raw.casefold()
        for index, value in enumerate(field.values):
            if value.casefold() == folded:
                return (index,)
        return MISSING
    if field.kind == "count":
        return (len(raw),)
    if field.kind == "number":
        pieces = _level_pieces(raw, field)
        if pieces is None:
            return MISSING
        return (0, *_numeric_key(pieces[1], pieces[3]))
    if field.kind == "range":
        pieces = _level_pieces(raw, field)
        if pieces is None:
            return MISSING
        prefix, number_text, suffix, plus = pieces
        for index, tier in enumerate(field.tiers):
            major = int(number_text.split(".", 1)[0])
            if tier.prefix == prefix and tier.suffix == suffix and tier.start <= major <= tier.end:
                return (index, *_numeric_key(number_text, plus))
        return MISSING
    return MISSING


def _canonical_display(field: FieldDef, raw: str | None) -> str:
    if not raw:
        return ""
    if field.kind in ("enum", "symbols"):
        folded = raw.casefold()
        for value in field.values:
            if value.casefold() == folded:
                return value
    return raw


def _cleanup_edges(value: str) -> str:
    return re.sub(r"^[\s\-_|/·•:：]+|[\s\-_|/·•:：]+$", "", value.strip())


def _capture(match: re.Match[str] | None, name: str) -> str | None:
    if match is None or name not in match.groupdict():
        return None
    return match.group(name)


def _useful_matches(pattern: re.Pattern[str], text: str, start: int = 0) -> list[re.Match[str]]:
    matches = [match for match in pattern.finditer(text, start) if match.end() > match.start()]
    captured = [match for match in matches if any(value is not None for value in match.groupdict().values())]
    return captured or matches


def _locate(text: str, compiled: CompiledRule) -> dict[str, str | None] | None:
    """제목 칸은 차트 토큰을 삼키지 않게, 토큰 쪽만 찾아 고른다."""
    if compiled.title_position == "absent":
        match = compiled.head.search(text) if compiled.head else None
        if not match:
            return None
        return {name: _capture(match, name) for name in match.groupdict()}

    if compiled.title_position == "start":
        if compiled.tail is None:
            return {"title": text}
        matches = _useful_matches(compiled.tail, text)
        if not matches:
            return None
        match = matches[-1]
        found = {name: _capture(match, name) for name in match.groupdict()}
        found["title"] = text[: match.start()]
        return found

    if compiled.title_position == "end":
        if compiled.head is None:
            return {"title": text}
        matches = _useful_matches(compiled.head, text)
        if not matches:
            return None
        match = matches[0]
        found = {name: _capture(match, name) for name in match.groupdict()}
        found["title"] = text[match.end() :]
        return found

    if compiled.head is None or compiled.tail is None:
        return None
    for head_match in _useful_matches(compiled.head, text):
        tails = _useful_matches(compiled.tail, text, head_match.end())
        if not tails:
            continue
        tail_match = tails[0]
        found = {name: _capture(head_match, name) for name in head_match.groupdict()}
        for name in tail_match.groupdict():
            found[name] = _capture(tail_match, name)
        found["title"] = text[head_match.end() : tail_match.start()]
        return found
    return None


def parse_title(title: str, compiled: CompiledRule) -> ParsedTitle:
    normalized = normalize_text(title)
    displays = {item.name: "" for item in compiled.fields}
    keys = {item.name: MISSING for item in compiled.fields}
    if "title" in displays:
        displays["title"] = normalized
        keys["title"] = (0, natural_key(normalized))

    found = _locate(normalized, compiled)
    if not found:
        return ParsedTitle(matched=False, displays=displays, keys=keys)

    for item in compiled.fields:
        raw = found.get(item.name)
        if item.kind == "text":
            cleaned = _cleanup_edges(raw or "")
            if not cleaned:
                cleaned = normalized
            displays[item.name] = cleaned
            keys[item.name] = (0, natural_key(cleaned))
            continue
        if raw:
            interpreted = _field_key(item, raw)
            if interpreted == MISSING:
                raw = None
        displays[item.name] = _canonical_display(item, raw)
        keys[item.name] = _field_key(item, raw)

    return ParsedTitle(matched=True, displays=displays, keys=keys)


def item_sort_key(
    title: str,
    position: int,
    compiled: CompiledRule,
    sort_order: list[str],
    unmatched_position: str = "normal",
) -> tuple:
    parsed = parse_title(title, compiled)
    key: list[object] = []
    if unmatched_position == "first":
        key.append(0 if not parsed.matched else 1)
    elif unmatched_position == "last":
        key.append(1 if not parsed.matched else 0)
    elif unmatched_position != "normal":
        raise ValueError("unmatched_position은 normal, first, last 중 하나여야 함")

    for name in sort_order:
        key.append(parsed.keys.get(normalize_field_name(name), MISSING))
    key.append(natural_key(title))
    key.append(position)
    return tuple(key)


def format_parse(title: str, template: str) -> str:
    compiled = compile_template(template)
    parsed = parse_title(title, compiled)
    if not parsed.matched:
        return "형식 미인식. 제목 전체로 정렬함."
    bits = []
    for item in compiled.fields:
        value = parsed.displays.get(item.name) or "(없음)"
        bits.append(f"{item.name}={value}")
    return "인식: " + " | ".join(bits)


def chart_label(parsed: ParsedTitle, compiled: CompiledRule) -> str:
    if not parsed.matched:
        return "형식 미인식"
    parts = [
        parsed.displays[item.name]
        for item in compiled.fields
        if item.name != "title" and parsed.displays.get(item.name)
    ]
    return " ".join(parts) if parts else "인식됨"


def _normalize_order(value: object, fallback: list[str]) -> list[str]:
    if not isinstance(value, list) or not value:
        return list(fallback)
    return [normalize_field_name(str(item)) for item in value]


def _normalize_rule(name: str, raw: object, fallback_sort: list[str]) -> dict:
    source = raw if isinstance(raw, dict) else {}
    template = str(source.get("template") or DMRV_TEMPLATE)
    try:
        compiled = compile_template(template)
        inferred = default_sort_order(compiled)
    except TemplateError:
        inferred = list(DEFAULT_SORT_ORDER)
    sort_order = _normalize_order(source.get("sort_order"), fallback_sort or inferred)
    rule = {
        "template": template,
        "sort_order": sort_order,
    }
    for key, value in source.items():
        if key not in rule:
            rule[key] = value
    return rule


def _normalize_playlist(raw: object, fallback_sort: list[str], fallback_unmatched: str) -> dict:
    source = raw if isinstance(raw, dict) else {}
    playlist = {
        "id": str(source.get("id", "")).strip(),
        "name": str(source.get("name", "")).strip(),
        "url": str(source.get("url", "")).strip(),
        "rule": str(source.get("rule") or "DMRV"),
        "sort_order": _normalize_order(source.get("sort_order"), fallback_sort),
        "unmatched_position": str(source.get("unmatched_position") or fallback_unmatched),
    }
    for key, value in source.items():
        if key not in playlist:
            playlist[key] = value
    if not playlist["id"] and playlist["url"]:
        try:
            playlist["id"] = extract_playlist_id(playlist["url"])
        except ValueError:
            pass
    if not playlist["name"]:
        playlist["name"] = playlist["id"] or "재생목록"
    return playlist


def normalize_config(raw: dict | None) -> dict:
    source = dict(raw or {})
    unmatched = str(source.get("unmatched_position") or "normal")
    if unmatched not in ("normal", "first", "last"):
        unmatched = "normal"

    try:
        max_moves = int(source.get("max_moves_per_run", 190))
    except (TypeError, ValueError):
        max_moves = 190

    legacy_sort = _normalize_order(source.get("sort_order"), DEFAULT_SORT_ORDER)
    rules_raw = source.get("rules")
    rules: dict[str, dict] = {}
    if isinstance(rules_raw, dict) and rules_raw:
        for name, rule in rules_raw.items():
            rules[str(name)] = _normalize_rule(str(name), rule, DEFAULT_SORT_ORDER)
    if "DMRV" not in rules:
        rules = {
            "DMRV": _normalize_rule("DMRV", {"template": DMRV_TEMPLATE, "sort_order": legacy_sort}, legacy_sort),
            **rules,
        }

    playlists_raw = source.get("playlists")
    playlists: list[dict] = []
    if isinstance(playlists_raw, list) and playlists_raw:
        fallback_sort = rules["DMRV"]["sort_order"]
        playlists = [
            _normalize_playlist(item, fallback_sort, unmatched) for item in playlists_raw
        ]
    else:
        legacy_url = str(source.get("playlist_url_or_id", "")).strip()
        if legacy_url:
            playlists = [
                _normalize_playlist(
                    {
                        "url": legacy_url,
                        "rule": "DMRV",
                        "sort_order": legacy_sort,
                        "unmatched_position": unmatched,
                    },
                    legacy_sort,
                    unmatched,
                )
            ]

    active = str(source.get("active_playlist_id", "")).strip()
    if not active and len(playlists) == 1:
        active = playlists[0]["id"]

    config = {
        "max_moves_per_run": max(0, max_moves),
        "dry_run": bool(source.get("dry_run", True)),
        "remove_deleted": bool(source.get("remove_deleted", True)),
        "remove_private": bool(source.get("remove_private", False)),
        "check_duplicates": bool(source.get("check_duplicates", True)),
        "unmatched_position": unmatched,
        "active_playlist_id": active,
        "rules": rules,
        "playlists": playlists,
    }
    reserved = set(config) | {"playlist_url_or_id", "sort_order"}
    for key, value in source.items():
        if key not in reserved:
            config[key] = value
    return config


def resolve_rule(config: dict, playlist: dict) -> SortContext:
    rules = config.get("rules") or {}
    rule_name = str(playlist.get("rule") or "DMRV")
    if rule_name not in rules:
        raise ValueError(f"재생목록에 지정한 규칙이 없음: {rule_name}")
    rule = rules[rule_name]
    compiled = compile_template(str(rule.get("template") or DMRV_TEMPLATE))
    sort_order = _normalize_order(
        playlist.get("sort_order") or rule.get("sort_order"),
        default_sort_order(compiled),
    )
    known = {item.name for item in compiled.fields}
    unknown = [name for name in sort_order if name not in known]
    if unknown:
        raise ValueError("정렬 우선순위에 규칙에 없는 칸이 있음: " + ", ".join(unknown))
    if not sort_order:
        sort_order = default_sort_order(compiled)
    unmatched = str(
        playlist.get("unmatched_position") or config.get("unmatched_position") or "normal"
    )
    if unmatched not in ("normal", "first", "last"):
        raise ValueError("unmatched_position은 normal, first, last 중 하나여야 함")
    return SortContext(
        rule_name=rule_name,
        template=compiled.template,
        sort_order=sort_order,
        unmatched_position=unmatched,
        compiled=compiled,
    )
