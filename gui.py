from __future__ import annotations

import queue
import threading
import tkinter as tk
import tkinter.font as tkfont
from tkinter import messagebox, simpledialog, ttk
from pathlib import Path
from typing import Any

from main import (
    QuotaMeter,
    interactive_login,
    load_config,
    playlist_reference,
    run_sort_session,
    save_config,
)
from rules import (
    DMRV_TEMPLATE,
    Block,
    TemplateError,
    Tier,
    compile_blocks,
    compile_template,
    default_blocks,
    default_sort_order,
    extract_playlist_id,
    format_parse,
    template_to_blocks,
)


UNMATCHED_LABELS = {
    "normal": "제목 사이에 섞기",
    "first": "맨 앞에 모으기",
    "last": "맨 뒤에 모으기",
}
LABEL_TO_UNMATCHED = {label: key for key, label in UNMATCHED_LABELS.items()}
LEVEL_MODES = ("number", "range", "symbols", "count")
LEVEL_MODE_LABELS = {
    "number": "숫자 (13, 13.5, 13+)",
    "range": "이어지는 구간 (1~30 다음 ♪1~♪10)",
    "symbols": "기호 목록",
    "count": "같은 기호 개수",
}


def _summarize(block: Block) -> str:
    mark = "[선택] " if block.optional else ""
    if block.kind == "title":
        return mark + "제목"
    if block.kind == "choice":
        return mark + f"{block.name}: " + " | ".join(block.values)
    if block.kind == "level":
        if block.level_mode == "range":
            detail = " | ".join(
                f"{tier.prefix}{tier.start}{tier.suffix}~{tier.prefix}{tier.end}{tier.suffix}"
                for tier in block.tiers
            )
        elif block.level_mode == "symbols":
            detail = " | ".join(block.values)
        elif block.level_mode == "count":
            detail = f"개수 {block.count_symbol}"
        else:
            detail = "숫자"
        return mark + f"{block.prefix}{block.name} ({detail})"
    if block.kind == "literal":
        return mark + f"글자: {block.text}"
    return mark + f"직접 입력: {block.source}"


def _chip_text(block: Block) -> str:
    if block.kind == "title":
        text = "제목"
    elif block.kind == "choice":
        text = " | ".join(block.values) or block.name
    elif block.kind == "level":
        if block.level_mode == "range":
            body = " | ".join(
                f"{tier.prefix}{tier.start}~{tier.prefix}{tier.end}" for tier in block.tiers
            )
        elif block.level_mode == "symbols":
            body = " | ".join(block.values)
        elif block.level_mode == "count":
            body = f"개수 {block.count_symbol}"
        else:
            body = "레벨"
        text = f"{block.prefix}{body}" if block.prefix else body
    elif block.kind == "literal":
        text = block.text
    else:
        text = "직접 입력"
    if block.optional:
        return f"[ {text} ]"
    return text


class App(tk.Tk):
    def __init__(self, config_path: Path | None = None) -> None:
        super().__init__()
        self.title("YouTube 재생목록 정렬")
        self.geometry("1100x760")
        self.minsize(960, 640)
        self._apply_font()

        self.config_path = config_path
        self.settings = load_config(config_path, create=False)
        self.queue: queue.Queue = queue.Queue()
        self.quota = QuotaMeter()
        self.quota.on_change = lambda: self.queue.put(("quota",))
        self.busy = False
        self.playlist_index: int | None = None
        self.current_rule: str | None = None
        self.blocks: list[Block] = []
        self.block_index: int | None = None
        self.editor_values: list[str] = []
        self.editor_tiers: list[Tier] = []
        self._loading_playlists = False
        self._loading_rules = False
        self._loading_blocks = False
        self._loading_form = False

        self._build()
        self.refresh_rule_combo()
        self.refresh_playlist_list()
        self.refresh_rule_list()
        self.after(100, self._poll)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _apply_font(self) -> None:
        try:
            font = tkfont.nametofont("TkDefaultFont")
            font.configure(family="Malgun Gothic", size=10)
            self.option_add("*Font", font)
        except tk.TclError:
            pass

    def _build(self) -> None:
        notebook = ttk.Notebook(self)
        notebook.pack(fill="both", expand=True, padx=8, pady=8)
        playlist_tab = ttk.Frame(notebook)
        rule_tab = ttk.Frame(notebook)
        notebook.add(playlist_tab, text="재생목록")
        notebook.add(rule_tab, text="규칙")
        self._build_playlist_tab(playlist_tab)
        self._build_rule_tab(rule_tab)

    def _build_playlist_tab(self, parent: ttk.Frame) -> None:
        body = ttk.Frame(parent)
        body.pack(fill="both", expand=True)

        left = ttk.Frame(body)
        left.pack(side="left", fill="y", padx=(0, 8), pady=4)
        ttk.Label(left, text="저장된 재생목록").pack(anchor="w")
        ttk.Label(left, text="Ctrl 또는 Shift로 여러 개").pack(anchor="w")
        self.playlist_list = tk.Listbox(
            left, width=36, height=18, exportselection=False, selectmode="extended"
        )
        self.playlist_list.pack(fill="y", expand=True)
        self.playlist_list.bind("<<ListboxSelect>>", self._on_playlist_selected)
        buttons = ttk.Frame(left)
        buttons.pack(fill="x", pady=4)
        ttk.Button(buttons, text="추가", command=self._add_playlist).pack(side="left")
        ttk.Button(buttons, text="삭제", command=self._delete_playlist).pack(side="left", padx=4)

        right = ttk.Frame(body)
        right.pack(side="left", fill="both", expand=True, pady=4)
        form = ttk.LabelFrame(right, text="선택한 재생목록")
        form.pack(fill="x")
        self.name_var = tk.StringVar()
        self.url_var = tk.StringVar()
        self.rule_var = tk.StringVar()
        self._labeled_entry(form, "이름", self.name_var, 0)
        self._labeled_entry(form, "URL 또는 ID", self.url_var, 1)
        ttk.Label(form, text="규칙").grid(row=2, column=0, sticky="w", padx=6, pady=4)
        self.rule_combo = ttk.Combobox(form, textvariable=self.rule_var, state="readonly")
        self.rule_combo.grid(row=2, column=1, sticky="ew", padx=6, pady=4)
        self.rule_combo.bind("<<ComboboxSelected>>", self._on_playlist_rule_changed)
        form.columnconfigure(1, weight=1)

        order = ttk.LabelFrame(right, text="정렬 우선순위")
        order.pack(fill="x", pady=6)
        self.sort_list = tk.Listbox(order, height=5, exportselection=False)
        self.sort_list.pack(side="left", fill="x", expand=True, padx=6, pady=6)
        order_buttons = ttk.Frame(order)
        order_buttons.pack(side="left", padx=6)
        ttk.Button(order_buttons, text="위로", command=lambda: self._move_sort(-1)).pack(fill="x")
        ttk.Button(order_buttons, text="아래로", command=lambda: self._move_sort(1)).pack(fill="x", pady=4)
        ttk.Label(order, text="위쪽 칸부터 먼저 비교합니다.").pack(side="left", padx=6)

        place = ttk.Frame(right)
        place.pack(fill="x")
        ttk.Label(place, text="형식을 못 읽은 영상").pack(side="left")
        self.unmatched_var = tk.StringVar(value=UNMATCHED_LABELS["normal"])
        self.unmatched_combo = ttk.Combobox(
            place,
            textvariable=self.unmatched_var,
            values=list(UNMATCHED_LABELS.values()),
            state="readonly",
            width=24,
        )
        self.unmatched_combo.pack(side="left", padx=6)

        common = ttk.LabelFrame(right, text="모든 재생목록에 적용")
        common.pack(fill="x", pady=6)
        self.delete_var = tk.BooleanVar(value=bool(self.settings.get("remove_deleted", True)))
        self.private_var = tk.BooleanVar(value=bool(self.settings.get("remove_private", False)))
        self.duplicate_var = tk.BooleanVar(value=bool(self.settings.get("check_duplicates", True)))
        self.moves_var = tk.StringVar(value=str(self.settings.get("max_moves_per_run", 190)))
        ttk.Checkbutton(common, text="삭제된 영상 제거", variable=self.delete_var).grid(
            row=0, column=0, sticky="w", padx=6, pady=2
        )
        ttk.Checkbutton(common, text="비공개 영상 제거", variable=self.private_var).grid(
            row=0, column=1, sticky="w", padx=6, pady=2
        )
        ttk.Checkbutton(common, text="중복 영상 보고", variable=self.duplicate_var).grid(
            row=1, column=0, sticky="w", padx=6, pady=2
        )
        ttk.Label(common, text="한 번에 최대 이동").grid(row=2, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(common, textvariable=self.moves_var, width=8).grid(row=2, column=1, sticky="w", padx=6)

        actions = ttk.Frame(right)
        actions.pack(fill="x", pady=4)
        ttk.Button(actions, text="저장", command=self._save_clicked).pack(side="left")
        self.preview_button = ttk.Button(actions, text="미리보기", command=lambda: self._start(False))
        self.preview_button.pack(side="left", padx=6)
        self.run_button = ttk.Button(actions, text="정렬 실행", command=lambda: self._start(True))
        self.run_button.pack(side="left")
        self.all_button = ttk.Button(
            actions, text="전체 정렬", command=lambda: self._start(True, everything=True)
        )
        self.all_button.pack(side="left", padx=6)

        self.quota_label = ttk.Label(parent, text=self.quota.text())
        self.quota_label.pack(fill="x", pady=(6, 0))

        self.log = tk.Text(parent, height=14, wrap="word", state="disabled")
        self.log.pack(fill="both", expand=True, padx=0, pady=(4, 0))

    def _build_rule_tab(self, parent: ttk.Frame) -> None:
        body = ttk.Frame(parent)
        body.pack(fill="both", expand=True)

        left = ttk.Frame(body)
        left.pack(side="left", fill="y", padx=(0, 8), pady=4)
        ttk.Label(left, text="규칙").pack(anchor="w")
        self.rule_list = tk.Listbox(left, width=28, height=16, exportselection=False)
        self.rule_list.pack(fill="y", expand=True)
        self.rule_list.bind("<<ListboxSelect>>", self._on_rule_selected)
        rule_buttons = ttk.Frame(left)
        rule_buttons.pack(fill="x", pady=4)
        ttk.Button(rule_buttons, text="새 규칙", command=self._add_rule).pack(fill="x")
        ttk.Button(rule_buttons, text="복제", command=self._duplicate_rule).pack(fill="x", pady=4)
        ttk.Button(rule_buttons, text="삭제", command=self._delete_rule).pack(fill="x")
        ttk.Button(rule_buttons, text="DMRV 기본으로", command=self._reset_dmrv).pack(fill="x", pady=4)

        right = ttk.Frame(body)
        right.pack(side="left", fill="both", expand=True, pady=4)
        name_row = ttk.Frame(right)
        name_row.pack(fill="x")
        ttk.Label(name_row, text="규칙 이름").pack(side="left")
        self.rule_name_var = tk.StringVar()
        self.rule_name_entry = ttk.Entry(name_row, textvariable=self.rule_name_var)
        self.rule_name_entry.pack(side="left", fill="x", expand=True, padx=6)

        ttk.Label(right, text="제목에서 찾는 순서").pack(anchor="w", pady=(8, 0))
        self.chip_frame = ttk.Frame(right)
        self.chip_frame.pack(fill="x", pady=4)

        lists = ttk.Frame(right)
        lists.pack(fill="both", expand=True)
        self.block_list = tk.Listbox(lists, height=8, exportselection=False)
        self.block_list.pack(side="left", fill="both", expand=True)
        self.block_list.bind("<<ListboxSelect>>", self._on_block_selected)
        block_buttons = ttk.Frame(lists)
        block_buttons.pack(side="left", fill="y", padx=6)
        ttk.Button(block_buttons, text="제목 추가", command=self._add_title_block).pack(fill="x")
        ttk.Button(block_buttons, text="선택 칸 추가", command=self._add_choice_block).pack(fill="x", pady=4)
        ttk.Button(block_buttons, text="레벨 칸 추가", command=self._add_level_block).pack(fill="x")
        ttk.Button(block_buttons, text="글자 추가", command=self._add_literal_block).pack(fill="x", pady=4)
        ttk.Button(block_buttons, text="위로", command=lambda: self._move_block(-1)).pack(fill="x")
        ttk.Button(block_buttons, text="아래로", command=lambda: self._move_block(1)).pack(fill="x", pady=4)
        ttk.Button(block_buttons, text="삭제", command=self._delete_block).pack(fill="x")

        editor = ttk.LabelFrame(right, text="선택한 칸")
        editor.pack(fill="x", pady=6)
        self.optional_var = tk.BooleanVar()
        self.optional_check = ttk.Checkbutton(editor, text="없어도 되는 칸", variable=self.optional_var)
        self.optional_check.grid(row=0, column=0, columnspan=4, sticky="w", padx=6, pady=4)
        self.name_label = ttk.Label(editor, text="칸 이름")
        self.name_label.grid(row=1, column=0, sticky="w", padx=6)
        self.field_name_var = tk.StringVar()
        self.field_name_entry = ttk.Entry(editor, textvariable=self.field_name_var, width=16)
        self.field_name_entry.grid(row=1, column=1, sticky="w", padx=6, pady=4)

        self.literal_var = tk.StringVar()
        self.literal_label = ttk.Label(editor, text="글자")
        self.literal_label.grid(row=2, column=0, sticky="w", padx=6)
        self.literal_entry = ttk.Entry(editor, textvariable=self.literal_var)
        self.literal_entry.grid(row=2, column=1, columnspan=3, sticky="ew", padx=6, pady=4)

        value_row = ttk.Frame(editor)
        self.value_row = value_row
        value_row.grid(row=3, column=0, columnspan=4, sticky="ew", padx=6, pady=4)
        self.value_list = tk.Listbox(value_row, height=4, exportselection=False)
        self.value_list.pack(side="left", fill="x", expand=True)
        value_side = ttk.Frame(value_row)
        value_side.pack(side="left", padx=6)
        self.value_var = tk.StringVar()
        ttk.Entry(value_side, textvariable=self.value_var, width=16).pack()
        ttk.Button(value_side, text="값 추가", command=self._add_editor_value).pack(fill="x", pady=4)
        ttk.Button(value_side, text="값 삭제", command=self._delete_editor_value).pack(fill="x")
        ttk.Button(value_side, text="값 위로", command=lambda: self._move_editor_value(-1)).pack(fill="x", pady=4)
        ttk.Button(value_side, text="값 아래로", command=lambda: self._move_editor_value(1)).pack(fill="x")

        self.level_mode_var = tk.StringVar(value=LEVEL_MODES[0])
        self.level_mode_label = ttk.Label(editor, text="레벨 방식")
        self.level_mode_label.grid(row=4, column=0, sticky="w", padx=6)
        self.level_mode_combo = ttk.Combobox(
            editor,
            textvariable=self.level_mode_var,
            values=list(LEVEL_MODE_LABELS.values()),
            state="readonly",
            width=42,
        )
        self.level_mode_combo.grid(row=4, column=1, columnspan=2, sticky="w", padx=6, pady=4)
        self.level_mode_combo.bind("<<ComboboxSelected>>", self._on_level_mode_changed)
        self.prefix_label = ttk.Label(editor, text="앞에 붙는 글자")
        self.prefix_label.grid(row=5, column=0, sticky="w", padx=6)
        self.prefix_var = tk.StringVar()
        self.prefix_entry = ttk.Entry(editor, textvariable=self.prefix_var, width=8)
        self.prefix_entry.grid(row=5, column=1, sticky="w", padx=6)

        tier_row = ttk.Frame(editor)
        self.tier_row = tier_row
        tier_row.grid(row=6, column=0, columnspan=4, sticky="ew", padx=6, pady=4)
        self.tier_list = tk.Listbox(tier_row, height=3, exportselection=False)
        self.tier_list.pack(side="left", fill="x", expand=True)
        tier_side = ttk.Frame(tier_row)
        tier_side.pack(side="left", padx=6)
        self.tier_prefix_var = tk.StringVar()
        self.tier_suffix_var = tk.StringVar()
        self.tier_start_var = tk.StringVar()
        self.tier_end_var = tk.StringVar()
        tier_inputs = ttk.Frame(tier_side)
        tier_inputs.pack()
        ttk.Entry(tier_inputs, textvariable=self.tier_prefix_var, width=4).pack(side="left")
        ttk.Entry(tier_inputs, textvariable=self.tier_start_var, width=4).pack(side="left", padx=2)
        ttk.Label(tier_inputs, text="~").pack(side="left")
        ttk.Entry(tier_inputs, textvariable=self.tier_end_var, width=4).pack(side="left", padx=2)
        ttk.Entry(tier_inputs, textvariable=self.tier_suffix_var, width=4).pack(side="left")
        ttk.Button(tier_side, text="구간 추가", command=self._add_tier).pack(fill="x", pady=4)
        ttk.Button(tier_side, text="구간 삭제", command=self._delete_tier).pack(fill="x")

        self.count_var = tk.StringVar()
        self.count_label = ttk.Label(editor, text="셀 기호")
        self.count_label.grid(row=7, column=0, sticky="w", padx=6)
        self.count_entry = ttk.Entry(editor, textvariable=self.count_var, width=8)
        self.count_entry.grid(row=7, column=1, sticky="w", padx=6, pady=4)
        editor.columnconfigure(1, weight=1)

        bottom = ttk.Frame(right)
        bottom.pack(fill="x")
        ttk.Button(bottom, text="이 칸 적용", command=self._apply_editor_clicked).pack(side="left")
        ttk.Button(bottom, text="규칙 저장", command=self._save_clicked).pack(side="left", padx=6)
        ttk.Button(bottom, text="문자열로 편집", command=self._edit_template_text).pack(side="left")

        sample = ttk.LabelFrame(right, text="제목 시험")
        sample.pack(fill="x", pady=6)
        self.sample_var = tk.StringVar(value="Megingjord 4B NM/7 PERFECT PLAY【DJMAX RESPECT V】")
        ttk.Entry(sample, textvariable=self.sample_var).pack(fill="x", padx=6, pady=4)
        ttk.Button(sample, text="나눠 보기", command=self._preview_sample).pack(anchor="w", padx=6)
        self.sample_result = ttk.Label(sample, text="", wraplength=640, justify="left")
        self.sample_result.pack(fill="x", padx=6, pady=4)

    def _labeled_entry(self, parent: ttk.LabelFrame, label: str, variable: tk.StringVar, row: int) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(parent, textvariable=variable).grid(row=row, column=1, sticky="ew", padx=6, pady=4)

    def _append_log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def refresh_playlist_list(self, select: int | None = None) -> None:
        self._loading_playlists = True
        try:
            self.playlist_list.delete(0, "end")
            for playlist in self.settings["playlists"]:
                name = playlist.get("name") or "재생목록"
                playlist_id = playlist.get("id") or ""
                label = f"{name} ({playlist_id})" if playlist_id else name
                self.playlist_list.insert("end", label)
            if select is None and self.settings["playlists"]:
                active = self.settings.get("active_playlist_id")
                select = 0
                for index, playlist in enumerate(self.settings["playlists"]):
                    if playlist.get("id") == active:
                        select = index
                        break
            if select is not None and self.settings["playlists"]:
                select = max(0, min(select, len(self.settings["playlists"]) - 1))
                self.playlist_list.selection_set(select)
                self.playlist_index = select
                self._load_playlist_form()
            else:
                self.playlist_index = None
        finally:
            self._loading_playlists = False

    def refresh_rule_list(self, select: str | None = None) -> None:
        names = list(self.settings["rules"])
        self._loading_rules = True
        try:
            self.rule_list.delete(0, "end")
            for name in names:
                self.rule_list.insert("end", name)
            if select is None and names:
                select = "DMRV" if "DMRV" in names else names[0]
            if select in names:
                index = names.index(select)
                self.rule_list.selection_set(index)
                self.current_rule = select
                self._load_rule(select)
        finally:
            self._loading_rules = False
        self.refresh_rule_combo()

    def refresh_rule_combo(self) -> None:
        names = list(self.settings["rules"])
        self.rule_combo.configure(values=names)
        if self.rule_var.get() not in names and names:
            self.rule_var.set(names[0])

    def _load_playlist_form(self) -> None:
        if self.playlist_index is None:
            return
        playlist = self.settings["playlists"][self.playlist_index]
        self._loading_form = True
        try:
            self.name_var.set(playlist.get("name", ""))
            self.url_var.set(playlist.get("url") or playlist.get("id") or "")
            rule_name = playlist.get("rule") or "DMRV"
            if rule_name not in self.settings["rules"]:
                rule_name = "DMRV"
            self.rule_var.set(rule_name)
            self.unmatched_var.set(UNMATCHED_LABELS.get(playlist.get("unmatched_position", "normal"), UNMATCHED_LABELS["normal"]))
            self.sort_list.delete(0, "end")
            for field in playlist.get("sort_order") or []:
                self.sort_list.insert("end", field)
        finally:
            self._loading_form = False

    def _commit_playlist_form(self, require_url: bool = False) -> None:
        if self.playlist_index is None:
            if require_url:
                raise ValueError("재생목록을 먼저 추가해야 함")
            return
        playlist = self.settings["playlists"][self.playlist_index]
        playlist["name"] = self.name_var.get().strip() or "재생목록"
        url = self.url_var.get().strip()
        playlist["url"] = url
        if url:
            playlist["id"] = extract_playlist_id(url)
        elif require_url:
            raise ValueError("재생목록 URL 또는 ID가 필요함")
        playlist["rule"] = self.rule_var.get() or "DMRV"
        playlist["sort_order"] = [str(item) for item in self.sort_list.get(0, "end")]
        playlist["unmatched_position"] = LABEL_TO_UNMATCHED.get(self.unmatched_var.get(), "normal")
        ids = [item.get("id") for item in self.settings["playlists"] if item.get("id")]
        if len(ids) != len(set(ids)):
            raise ValueError("같은 재생목록이 두 번 저장되어 있음")

    def _commit_globals(self) -> None:
        try:
            moves = int(self.moves_var.get().strip())
        except ValueError as error:
            raise ValueError("한 번에 최대 이동은 숫자여야 함") from error
        if moves < 0:
            raise ValueError("한 번에 최대 이동은 0 이상이어야 함")
        self.settings["max_moves_per_run"] = moves
        self.settings["remove_deleted"] = bool(self.delete_var.get())
        self.settings["remove_private"] = bool(self.private_var.get())
        self.settings["check_duplicates"] = bool(self.duplicate_var.get())
        if self.playlist_index is not None:
            self.settings["active_playlist_id"] = self.settings["playlists"][self.playlist_index].get("id", "")

    def _store_current_rule(self) -> None:
        if not self.current_rule:
            return
        self._apply_editor()
        new_name = self.rule_name_var.get().strip() or self.current_rule
        if self.current_rule == "DMRV":
            new_name = "DMRV"
        elif new_name != self.current_rule and new_name in self.settings["rules"]:
            raise ValueError("같은 이름의 규칙이 있음")
        template = compile_blocks(self.blocks)
        compiled = compile_template(template)
        rule = dict(self.settings["rules"].get(self.current_rule, {}))
        known = {item.name for item in compiled.fields}
        kept = [name for name in rule.get("sort_order", []) if name in known]
        if not kept:
            kept = default_sort_order(compiled)
        rule["template"] = template
        rule["sort_order"] = kept
        if new_name != self.current_rule:
            self.settings["rules"].pop(self.current_rule, None)
            for playlist in self.settings["playlists"]:
                if playlist.get("rule") == self.current_rule:
                    playlist["rule"] = new_name
            self.current_rule = new_name
        self.settings["rules"][self.current_rule] = rule

    def persist(self) -> None:
        self._store_current_rule()
        self._commit_playlist_form(require_url=False)
        self._commit_globals()
        save_config(self.settings, self.config_path)
        self.refresh_playlist_list(self.playlist_index)
        self.refresh_rule_list(self.current_rule)

    def _save_clicked(self) -> None:
        try:
            self.persist()
        except (ValueError, TemplateError) as error:
            messagebox.showerror("저장", str(error))
            return
        self._append_log("설정을 저장함.")

    def _focused_playlist_index(self) -> int | None:
        selection = self.playlist_list.curselection()
        if not selection:
            return None
        try:
            active = int(self.playlist_list.index("active"))
        except (tk.TclError, TypeError, ValueError):
            active = int(selection[-1])
        if active in selection:
            return active
        return int(selection[-1])

    def _on_playlist_selected(self, _event: object | None = None) -> None:
        if self._loading_playlists:
            return
        new_index = self._focused_playlist_index()
        if new_index is None or new_index == self.playlist_index:
            return
        try:
            self._commit_playlist_form(require_url=False)
        except ValueError as error:
            messagebox.showerror("재생목록", str(error))
            self._reselect_playlist(self.playlist_index)
            return
        self.playlist_index = new_index
        self._load_playlist_form()

    def _reselect_playlist(self, index: int | None) -> None:
        self._loading_playlists = True
        try:
            self.playlist_list.selection_clear(0, "end")
            if index is not None:
                self.playlist_list.selection_set(index)
        finally:
            self._loading_playlists = False

    def _add_playlist(self) -> None:
        try:
            self._commit_playlist_form(require_url=False)
        except ValueError as error:
            messagebox.showerror("재생목록", str(error))
            return
        sort_order = list(self.settings["rules"].get("DMRV", {}).get("sort_order") or ["title", "button", "difficulty", "level"])
        self.settings["playlists"].append(
            {
                "id": "",
                "name": "새 재생목록",
                "url": "",
                "rule": "DMRV",
                "sort_order": sort_order,
                "unmatched_position": "normal",
            }
        )
        self.refresh_playlist_list(len(self.settings["playlists"]) - 1)

    def _delete_playlist(self) -> None:
        try:
            self._commit_playlist_form(require_url=False)
        except ValueError as error:
            messagebox.showerror("재생목록", str(error))
            return
        selection = [int(index) for index in self.playlist_list.curselection()]
        if not selection and self.playlist_index is not None:
            selection = [self.playlist_index]
        if not selection:
            return
        if len(selection) == 1:
            playlist = self.settings["playlists"][selection[0]]
            prompt = f"{playlist.get('name')} 재생목록 설정을 지울까요?"
        else:
            prompt = f"선택한 {len(selection)}개 재생목록 설정을 지울까요?"
        if not messagebox.askyesno("삭제", prompt):
            return
        for index in sorted(selection, reverse=True):
            del self.settings["playlists"][index]
        self.playlist_index = None
        self.refresh_playlist_list()

    def _on_playlist_rule_changed(self, _event: object | None = None) -> None:
        if self._loading_form:
            return
        rule = self.settings["rules"].get(self.rule_var.get())
        if not rule:
            return
        self.sort_list.delete(0, "end")
        for field in rule.get("sort_order") or []:
            self.sort_list.insert("end", field)

    def _move_sort(self, delta: int) -> None:
        selection = self.sort_list.curselection()
        if not selection:
            return
        index = selection[0]
        new_index = index + delta
        if not 0 <= new_index < self.sort_list.size():
            return
        text = self.sort_list.get(index)
        self.sort_list.delete(index)
        self.sort_list.insert(new_index, text)
        self.sort_list.selection_set(new_index)

    def _load_rule(self, name: str) -> None:
        rule = self.settings["rules"][name]
        template = str(rule.get("template") or DMRV_TEMPLATE)
        try:
            self.blocks = template_to_blocks(template)
        except TemplateError:
            self.blocks = [Block(kind="raw", source=template)]
        self.current_rule = name
        self.rule_name_var.set(name)
        self.rule_name_entry.configure(state="disabled" if name == "DMRV" else "normal")
        self.block_index = 0 if self.blocks else None
        self._refresh_block_list()
        self._refresh_chips()
        self._load_editor()

    def _on_rule_selected(self, _event: object | None = None) -> None:
        if self._loading_rules:
            return
        selection = self.rule_list.curselection()
        if not selection:
            return
        name = self.rule_list.get(selection[0])
        if name == self.current_rule:
            return
        try:
            self._store_current_rule()
        except (ValueError, TemplateError) as error:
            messagebox.showerror("규칙", str(error))
            self._reselect_rule(self.current_rule)
            return
        self._load_rule(name)

    def _reselect_rule(self, name: str | None) -> None:
        self._loading_rules = True
        try:
            names = list(self.rule_list.get(0, "end"))
            self.rule_list.selection_clear(0, "end")
            if name in names:
                self.rule_list.selection_set(names.index(name))
        finally:
            self._loading_rules = False

    def _unique_rule_name(self, base: str) -> str:
        if base not in self.settings["rules"]:
            return base
        number = 2
        while f"{base} {number}" in self.settings["rules"]:
            number += 1
        return f"{base} {number}"

    def _add_rule(self) -> None:
        try:
            self._store_current_rule()
        except (ValueError, TemplateError) as error:
            messagebox.showerror("규칙", str(error))
            return
        name = self._unique_rule_name("새 규칙")
        template = compile_blocks(default_blocks())
        self.settings["rules"][name] = {
            "template": template,
            "sort_order": ["title", "button", "difficulty", "level"],
        }
        self.refresh_rule_list(name)

    def _duplicate_rule(self) -> None:
        if not self.current_rule:
            return
        try:
            self._store_current_rule()
        except (ValueError, TemplateError) as error:
            messagebox.showerror("규칙", str(error))
            return
        source = self.settings["rules"][self.current_rule]
        name = self._unique_rule_name(f"{self.current_rule} 복사")
        self.settings["rules"][name] = {
            "template": source.get("template") or DMRV_TEMPLATE,
            "sort_order": list(source.get("sort_order") or []),
        }
        self.refresh_rule_list(name)

    def _delete_rule(self) -> None:
        if self.current_rule == "DMRV":
            messagebox.showinfo("규칙", "기본 규칙 DMRV는 지울 수 없음. 내용은 바꿀 수 있음.")
            return
        if not self.current_rule:
            return
        users = [
            playlist.get("name") or playlist.get("id")
            for playlist in self.settings["playlists"]
            if playlist.get("rule") == self.current_rule
        ]
        if users:
            messagebox.showerror("규칙", "이 규칙을 쓰는 재생목록이 있음: " + ", ".join(users))
            return
        if not messagebox.askyesno("규칙", f"{self.current_rule} 규칙을 지울까요?"):
            return
        self.settings["rules"].pop(self.current_rule, None)
        self.current_rule = None
        self.refresh_rule_list()

    def _reset_dmrv(self) -> None:
        if self.current_rule and self.current_rule != "DMRV":
            try:
                self._store_current_rule()
            except (ValueError, TemplateError) as error:
                messagebox.showerror("규칙", str(error))
                return
        self.settings["rules"]["DMRV"] = {
            "template": DMRV_TEMPLATE,
            "sort_order": ["title", "button", "difficulty", "level"],
        }
        self.refresh_rule_list("DMRV")

    def _refresh_block_list(self) -> None:
        self._loading_blocks = True
        try:
            self.block_list.delete(0, "end")
            for block in self.blocks:
                self.block_list.insert("end", _summarize(block))
            if self.block_index is not None and self.blocks:
                self.block_list.selection_set(self.block_index)
                self.block_list.see(self.block_index)
        finally:
            self._loading_blocks = False

    def _refresh_chips(self) -> None:
        for child in self.chip_frame.winfo_children():
            child.destroy()
        colors = {
            "title": "#E7F6EC",
            "choice": "#E8F0FE",
            "level": "#F3E8FD",
            "literal": "#FFF4E5",
            "raw": "#FDECEC",
        }
        for block in self.blocks:
            tk.Label(
                self.chip_frame,
                text=_chip_text(block),
                bg=colors.get(block.kind, "#F5F5F5"),
                padx=8,
                pady=4,
                relief="groove",
            ).pack(side="left", padx=3, pady=4)

    def _on_block_selected(self, _event: object | None = None) -> None:
        if self._loading_blocks:
            return
        selection = self.block_list.curselection()
        if not selection:
            return
        new_index = selection[0]
        if new_index == self.block_index:
            return
        self._apply_editor()
        self.block_index = new_index
        self._loading_blocks = True
        try:
            self.block_list.selection_clear(0, "end")
            self.block_list.selection_set(new_index)
        finally:
            self._loading_blocks = False
        self._load_editor()

    def _load_editor(self) -> None:
        block = self._current_block()
        self.editor_values = []
        self.editor_tiers = []
        self.value_list.delete(0, "end")
        self.tier_list.delete(0, "end")
        if block is None:
            return
        self.optional_var.set(block.optional)
        self.field_name_var.set(block.name)
        self.literal_var.set(block.text)
        self.prefix_var.set(block.prefix)
        self.count_var.set(block.count_symbol)
        mode_label = LEVEL_MODE_LABELS.get(block.level_mode, LEVEL_MODE_LABELS["number"])
        self.level_mode_var.set(mode_label)
        if block.kind == "choice":
            self.editor_values = list(block.values)
        elif block.kind == "level" and block.level_mode == "symbols":
            self.editor_values = list(block.values)
        elif block.kind == "level" and block.level_mode == "range":
            self.editor_tiers = list(block.tiers)
        for value in self.editor_values:
            self.value_list.insert("end", value)
        self._refresh_tier_list()
        self._show_editor_fields(block)

    def _show_row(self, widgets: list[tk.Widget], visible: bool) -> None:
        for widget in widgets:
            if visible:
                widget.grid()
            else:
                widget.grid_remove()

    def _show_editor_fields(self, block: Block) -> None:
        kind = block.kind
        mode = self._selected_level_mode() if kind == "level" else ""
        self._show_row([self.optional_check], kind != "raw")
        self._show_row([self.name_label, self.field_name_entry], kind in ("choice", "level"))
        self._show_row([self.literal_label, self.literal_entry], kind == "literal")
        self._show_row([self.value_row], kind == "choice" or mode == "symbols")
        self._show_row(
            [self.level_mode_label, self.level_mode_combo, self.prefix_label, self.prefix_entry],
            kind == "level",
        )
        self._show_row([self.tier_row], kind == "level" and mode == "range")
        self._show_row([self.count_label, self.count_entry], kind == "level" and mode == "count")

    def _current_block(self) -> Block | None:
        if self.block_index is None or not 0 <= self.block_index < len(self.blocks):
            return None
        return self.blocks[self.block_index]

    def _apply_editor(self) -> None:
        block = self._current_block()
        if block is None:
            return
        block.optional = bool(self.optional_var.get())
        if block.kind == "literal":
            block.text = self.literal_var.get().strip()
        elif block.kind == "choice":
            block.name = self.field_name_var.get().strip() or block.name or "field"
            block.values = list(self.editor_values)
        elif block.kind == "level":
            block.name = self.field_name_var.get().strip() or block.name or "level"
            block.level_mode = self._selected_level_mode()
            block.prefix = self.prefix_var.get()
            block.count_symbol = self.count_var.get()
            block.values = list(self.editor_values) if block.level_mode == "symbols" else []
            block.tiers = list(self.editor_tiers) if block.level_mode == "range" else []
        elif block.kind == "raw":
            return
        if self.block_index is not None:
            self._loading_blocks = True
            try:
                self.block_list.delete(self.block_index)
                self.block_list.insert(self.block_index, _summarize(block))
                self.block_list.selection_set(self.block_index)
            finally:
                self._loading_blocks = False
        self._refresh_chips()

    def _apply_editor_clicked(self) -> None:
        self._apply_editor()
        self._preview_sample()

    def _selected_level_mode(self) -> str:
        label = self.level_mode_var.get()
        for mode, text in LEVEL_MODE_LABELS.items():
            if text == label:
                return mode
        if label in LEVEL_MODES:
            return label
        return "number"

    def _on_level_mode_changed(self, _event: object | None = None) -> None:
        block = self._current_block()
        if block is None or block.kind != "level":
            return
        block.level_mode = self._selected_level_mode()
        self._show_editor_fields(block)

    def _add_editor_value(self) -> None:
        value = self.value_var.get().strip()
        if not value:
            return
        self.editor_values.append(value)
        self.value_list.insert("end", value)
        self.value_var.set("")

    def _delete_editor_value(self) -> None:
        selection = self.value_list.curselection()
        if not selection:
            return
        index = selection[0]
        del self.editor_values[index]
        self.value_list.delete(index)

    def _move_editor_value(self, delta: int) -> None:
        selection = self.value_list.curselection()
        if not selection:
            return
        index = selection[0]
        new_index = index + delta
        if not 0 <= new_index < len(self.editor_values):
            return
        self.editor_values[index], self.editor_values[new_index] = (
            self.editor_values[new_index],
            self.editor_values[index],
        )
        self.value_list.delete(0, "end")
        for value in self.editor_values:
            self.value_list.insert("end", value)
        self.value_list.selection_set(new_index)

    def _refresh_tier_list(self) -> None:
        self.tier_list.delete(0, "end")
        for tier in self.editor_tiers:
            self.tier_list.insert(
                "end",
                f"{tier.prefix}{tier.start}{tier.suffix} ~ {tier.prefix}{tier.end}{tier.suffix}",
            )

    def _add_tier(self) -> None:
        try:
            start = int(self.tier_start_var.get().strip())
            end = int(self.tier_end_var.get().strip())
        except ValueError:
            messagebox.showerror("구간", "시작과 끝은 정수여야 함")
            return
        if start > end:
            messagebox.showerror("구간", "시작이 끝보다 큼")
            return
        self.editor_tiers.append(
            Tier(
                self.tier_prefix_var.get(),
                self.tier_suffix_var.get(),
                start,
                end,
            )
        )
        self._refresh_tier_list()

    def _delete_tier(self) -> None:
        selection = self.tier_list.curselection()
        if not selection:
            return
        del self.editor_tiers[selection[0]]
        self._refresh_tier_list()

    def _insert_block(self, block: Block) -> None:
        self._apply_editor()
        self.blocks.append(block)
        self.block_index = len(self.blocks) - 1
        self._refresh_block_list()
        self._refresh_chips()
        self._load_editor()

    def _unique_field_name(self, base: str) -> str:
        names = {block.name for block in self.blocks if block.name}
        if base not in names:
            return base
        number = 2
        while f"{base}{number}" in names:
            number += 1
        return f"{base}{number}"

    def _add_title_block(self) -> None:
        if any(block.kind == "title" for block in self.blocks):
            messagebox.showinfo("제목", "제목 칸은 하나만 둘 수 있음")
            return
        self._insert_block(Block(kind="title", name="title"))

    def _add_choice_block(self) -> None:
        existing = {block.name for block in self.blocks}
        base = "button" if "button" not in existing else "difficulty" if "difficulty" not in existing else "field"
        self._insert_block(
            Block(kind="choice", name=self._unique_field_name(base), values=["A", "B"])
        )

    def _add_level_block(self) -> None:
        self._insert_block(
            Block(
                kind="level",
                name=self._unique_field_name("level"),
                level_mode="number",
                prefix="/",
                optional=True,
            )
        )

    def _add_literal_block(self) -> None:
        self._insert_block(Block(kind="literal", text="문구", optional=True))

    def _move_block(self, delta: int) -> None:
        if self.block_index is None:
            return
        self._apply_editor()
        new_index = self.block_index + delta
        if not 0 <= new_index < len(self.blocks):
            return
        self.blocks[self.block_index], self.blocks[new_index] = (
            self.blocks[new_index],
            self.blocks[self.block_index],
        )
        self.block_index = new_index
        self._refresh_block_list()
        self._refresh_chips()

    def _delete_block(self) -> None:
        if self.block_index is None or not self.blocks:
            return
        del self.blocks[self.block_index]
        if self.blocks:
            self.block_index = min(self.block_index, len(self.blocks) - 1)
        else:
            self.block_index = None
        self._refresh_block_list()
        self._refresh_chips()
        self._load_editor()

    def _current_template(self) -> str:
        self._apply_editor()
        return compile_blocks(self.blocks)

    def _preview_sample(self) -> None:
        try:
            template = self._current_template()
            self.sample_result.configure(text=format_parse(self.sample_var.get(), template))
        except TemplateError as error:
            self.sample_result.configure(text=str(error))

    def _edit_template_text(self) -> None:
        try:
            current = self._current_template()
        except TemplateError:
            current = self.settings["rules"].get(self.current_rule or "", {}).get("template", DMRV_TEMPLATE)
        dialog = tk.Toplevel(self)
        dialog.title("템플릿 문자열")
        dialog.geometry("760x220")
        text = tk.Text(dialog, wrap="word", height=6)
        text.pack(fill="both", expand=True, padx=8, pady=8)
        text.insert("1.0", current)

        def apply_text() -> None:
            template = text.get("1.0", "end").strip()
            try:
                compile_template(template)
                blocks = template_to_blocks(template)
            except TemplateError as error:
                messagebox.showerror("템플릿", str(error), parent=dialog)
                return
            self.blocks = blocks
            self.block_index = 0 if blocks else None
            self._refresh_block_list()
            self._refresh_chips()
            self._load_editor()
            dialog.destroy()

        ttk.Button(dialog, text="적용", command=apply_text).pack(anchor="e", padx=8, pady=8)

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.preview_button.configure(state=state)
        self.run_button.configure(state=state)
        self.all_button.configure(state=state)

    def _playlists_for_run(self, everything: bool) -> list[dict[str, Any]]:
        if everything:
            missing: list[str] = []
            chosen: list[dict[str, Any]] = []
            for item in self.settings["playlists"]:
                if playlist_reference(item):
                    chosen.append(dict(item))
                else:
                    missing.append(str(item.get("name") or "재생목록"))
            if missing:
                self._append_log("URL이 없어 건너뜀: " + ", ".join(missing))
            if not chosen:
                raise ValueError("URL이 있는 재생목록이 없음")
            return chosen

        selection = [int(index) for index in self.playlist_list.curselection()]
        if not selection and self.playlist_index is not None:
            selection = [self.playlist_index]
        if not selection:
            raise ValueError("재생목록을 선택해야 함")
        chosen = []
        for index in selection:
            playlist = self.settings["playlists"][index]
            if not playlist_reference(playlist):
                name = playlist.get("name") or "재생목록"
                raise ValueError(f"{name}에 URL 또는 ID가 없음")
            chosen.append(dict(playlist))
        return chosen

    def _start(self, apply: bool, *, everything: bool = False) -> None:
        if self.busy:
            return
        try:
            self._store_current_rule()
            self._commit_playlist_form(require_url=False)
            self._commit_globals()
            save_config(self.settings, self.config_path)
            playlists = self._playlists_for_run(everything)
        except (ValueError, TemplateError) as error:
            messagebox.showerror("실행", str(error))
            return
        settings = json_copy(self.settings)
        self._set_busy(True)
        self._append_log("-----")
        if everything:
            self._append_log(f"저장된 재생목록 {len(playlists)}개를 정렬합니다.")
        elif len(playlists) > 1:
            verb = "정렬" if apply else "미리보기"
            self._append_log(f"선택한 재생목록 {len(playlists)}개를 {verb}합니다.")
        thread = threading.Thread(
            target=self._run_thread,
            args=(settings, playlists, apply),
            daemon=True,
        )
        thread.start()

    def _run_thread(self, settings: dict[str, Any], playlists: list[dict[str, Any]], apply: bool) -> None:
        try:
            worst = 0
            for playlist in playlists:
                name = playlist.get("name") or playlist.get("id") or "재생목록"
                self.queue.put(("log", f"===== {name} ====="))
                code = run_sort_session(
                    settings,
                    playlist,
                    apply=apply,
                    log=lambda text: self.queue.put(("log", text)),
                    confirm_delete=lambda count: self._ask("confirm_delete", count),
                    confirm_moves=lambda count: self._ask("confirm_moves", count),
                    interactive=self._request_login,
                    quota=self.quota,
                )
                worst = max(worst, code)
                if code == 2:
                    self.queue.put(("log", "quota가 부족해 남은 재생목록은 실행하지 않음."))
                    break
            self.queue.put(("done", 0 if worst == 0 else 1))
        except Exception as error:
            self.queue.put(("log", f"오류: {error}"))
            self.queue.put(("done", 1))

    def _request_login(self):
        box: dict[str, Any] = {}
        event = threading.Event()
        self.queue.put(("login", box, event))
        event.wait()
        if box.get("error"):
            raise box["error"]
        return box["credentials"]

    def _ask(self, kind: str, count: int) -> bool:
        box: dict[str, bool] = {}
        event = threading.Event()
        self.queue.put((kind, count, box, event))
        event.wait()
        return bool(box.get("ok"))

    def _poll(self) -> None:
        try:
            while True:
                message = self.queue.get_nowait()
                self._handle(message)
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _handle(self, message: tuple) -> None:
        kind = message[0]
        if kind == "quota":
            self.quota_label.configure(text=self.quota.text())
            return
        if kind == "log":
            self._append_log(str(message[1]))
            return
        if kind == "done":
            self._append_log("완료." if message[1] == 0 else "끝남. 로그를 확인하면 됨.")
            self._set_busy(False)
            return
        if kind == "login":
            _kind, box, event = message
            self._append_log("Google 로그인 창을 엽니다.")
            self.update_idletasks()
            try:
                def paint(text: str) -> None:
                    self._append_log(text)
                    self.update_idletasks()

                box["credentials"] = interactive_login(paint)
            except Exception as error:
                box["error"] = error
            finally:
                event.set()
            return
        if kind == "confirm_delete":
            _kind, count, box, event = message
            answer = simpledialog.askstring(
                "삭제 확인",
                f"{count}개를 지우려면 DELETE 를 입력하세요.",
                parent=self,
            )
            box["ok"] = answer == "DELETE"
            event.set()
            return
        if kind == "confirm_moves":
            _kind, count, box, event = message
            answer = simpledialog.askstring(
                "정렬 확인",
                f"{count}개를 이동하려면 YES 를 입력하세요.",
                parent=self,
            )
            box["ok"] = answer == "YES"
            event.set()

    def _on_close(self) -> None:
        if self.busy:
            messagebox.showinfo("실행 중", "정렬이 끝난 뒤에 닫을 수 있음.")
            return
        try:
            self.persist()
        except (ValueError, TemplateError) as error:
            if not messagebox.askyesno("종료", f"{error}\n저장하지 않고 닫을까요?"):
                return
        self.destroy()


def json_copy(value: dict[str, Any]) -> dict[str, Any]:
    import json

    return json.loads(json.dumps(value))


def launch(config_path: Path | None = None) -> None:
    try:
        from ctypes import windll

        windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    app = App(config_path)
    app.mainloop()
