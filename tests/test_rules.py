import unittest

from rules import (
    DMRV_TEMPLATE,
    Block,
    Tier,
    compile_blocks,
    compile_template,
    default_blocks,
    format_parse,
    item_sort_key,
    normalize_config,
    parse_title,
    resolve_rule,
    template_to_blocks,
)


def _order(titles: list[str], template: str, sort_order: list[str]) -> list[str]:
    compiled = compile_template(template)
    ranked = sorted(
        enumerate(titles),
        key=lambda pair: item_sort_key(pair[1], pair[0], compiled, sort_order),
    )
    return [title for _, title in ranked]


class RuleTests(unittest.TestCase):
    def test_default_template_round_trip(self) -> None:
        self.assertEqual(compile_blocks(default_blocks()), DMRV_TEMPLATE)
        self.assertEqual(template_to_blocks(DMRV_TEMPLATE), default_blocks())

    def test_level_prefix_survives_save(self) -> None:
        blocks = [
            Block(kind="title", name="title"),
            Block(kind="level", name="level", level_mode="number", prefix="Lv.", optional=True),
        ]
        template = compile_blocks(blocks)
        self.assertEqual(template, "{title} [Lv.{level}]")
        restored = template_to_blocks(template)
        self.assertEqual(restored, blocks)
        self.assertEqual(restored[1].kind, "level")
        self.assertEqual(restored[1].prefix, "Lv.")

        compiled = compile_template(template)
        parsed = parse_title("Song Name Lv.13+", compiled)
        self.assertEqual(parsed.displays["title"], "Song Name")
        self.assertEqual(parsed.displays["level"], "13+")
        spaced = parse_title("Song Name Lv. 13", compiled)
        self.assertEqual(spaced.displays["level"], "13")

        separate = [
            Block(kind="title", name="title"),
            Block(kind="literal", text="PLAY"),
            Block(kind="level", name="level", level_mode="number"),
        ]
        separate_template = compile_blocks(separate)
        self.assertEqual(template_to_blocks(separate_template), separate)

    def test_dmrv_examples(self) -> None:
        compiled = compile_template(DMRV_TEMPLATE)
        plain = parse_title("End of the Moonlight 5B MX", compiled)
        self.assertTrue(plain.matched)
        self.assertEqual(plain.displays["title"], "End of the Moonlight")
        self.assertEqual(plain.displays["button"], "5B")
        self.assertEqual(plain.displays["difficulty"], "MX")
        self.assertEqual(plain.displays["level"], "")

        full = parse_title(
            "Megingjord 4B NM/7 PERFECT PLAY【DJMAX RESPECT V】",
            compiled,
        )
        self.assertEqual(full.displays["title"], "Megingjord")
        self.assertEqual(full.displays["button"], "4B")
        self.assertEqual(full.displays["difficulty"], "NM")
        self.assertEqual(full.displays["level"], "7")

        spaced = parse_title("Track 15 4b nm / 13+", compiled)
        self.assertEqual(spaced.displays["title"], "Track 15")
        self.assertEqual(spaced.displays["button"], "4B")
        self.assertEqual(spaced.displays["difficulty"], "NM")
        self.assertEqual(spaced.displays["level"], "13+")

    def test_last_chart_token_wins(self) -> None:
        compiled = compile_template(DMRV_TEMPLATE)
        parsed = parse_title("4B Boy 5B MX", compiled)
        self.assertEqual(parsed.displays["title"], "4B Boy")
        self.assertEqual(parsed.displays["button"], "5B")

    def test_digit_before_button_is_not_a_chart(self) -> None:
        compiled = compile_template(DMRV_TEMPLATE)
        parsed = parse_title("Stage 18B NM", compiled)
        self.assertFalse(parsed.matched)

    def test_numeric_level_order(self) -> None:
        titles = [
            "S 4B NM/14",
            "S 4B NM/13+",
            "S 4B NM/13.8",
            "S 4B NM/13",
            "S 4B NM/13.5",
        ]
        ordered = _order(titles, DMRV_TEMPLATE, ["title", "button", "difficulty", "level"])
        self.assertEqual(
            ordered,
            [
                "S 4B NM/13",
                "S 4B NM/13.5",
                "S 4B NM/13.8",
                "S 4B NM/13+",
                "S 4B NM/14",
            ],
        )

    def test_tier_level_continues_after_numbers(self) -> None:
        blocks = default_blocks()
        blocks[3] = Block(
            kind="level",
            name="level",
            level_mode="range",
            prefix="/",
            optional=True,
            tiers=[Tier("", "", 1, 30), Tier("♪", "", 1, 10)],
        )
        template = compile_blocks(blocks)
        self.assertIn("{level:1~30|♪1~♪10}", template)
        self.assertEqual(template_to_blocks(template), blocks)
        titles = [
            "S 4B NM/♪10",
            "S 4B NM/♪2",
            "S 4B NM/♪1",
            "S 4B NM/30+",
            "S 4B NM/30",
            "S 4B NM/9",
            "S 4B NM/31",
            "S 4B NM/♪11",
        ]
        ordered = _order(titles, template, ["level"])
        self.assertEqual(
            ordered[:6],
            [
                "S 4B NM/9",
                "S 4B NM/30",
                "S 4B NM/30+",
                "S 4B NM/♪1",
                "S 4B NM/♪2",
                "S 4B NM/♪10",
            ],
        )
        self.assertEqual(ordered[6:], ["S 4B NM/31", "S 4B NM/♪11"])
        outside = parse_title("S 4B NM/31", compile_template(template))
        self.assertTrue(outside.matched)
        self.assertEqual(outside.displays["level"], "")

    def test_chart_first_title(self) -> None:
        template = "{button:4B|5B|6B|8B} {difficulty:NM|HD|MX|SC}[/{level}] {title}"
        parsed = parse_title("4B NM / End of the Moonlight - SDVX edit", compile_template(template))
        self.assertEqual(parsed.displays["title"], "End of the Moonlight - SDVX edit")
        self.assertEqual(parsed.displays["button"], "4B")

    def test_natural_title_order(self) -> None:
        ordered = _order(
            ["Song 10 4B NM", "Song 2 4B NM"],
            DMRV_TEMPLATE,
            ["title", "button", "difficulty", "level"],
        )
        self.assertEqual(ordered, ["Song 2 4B NM", "Song 10 4B NM"])

    def test_count_and_symbols(self) -> None:
        count_template = "{title} {level:count(♪)}"
        count_compiled = compile_template(count_template)
        self.assertEqual(parse_title("A ♪♪", count_compiled).keys["level"], (2,))
        ordered = _order(
            ["A ♪♪♪", "A ♪", "A ♪♪"],
            count_template,
            ["title", "level"],
        )
        self.assertEqual(ordered, ["A ♪", "A ♪♪", "A ♪♪♪"])

        symbol_template = "{title} {level:♪|♪♪|♪♪♪}"
        parsed = parse_title("A ♪♪", compile_template(symbol_template))
        self.assertEqual(parsed.displays["level"], "♪♪")
        self.assertEqual(parsed.keys["level"], (1,))

    def test_unmatched_position(self) -> None:
        compiled = compile_template(DMRV_TEMPLATE)
        titles = ["Zoo", "Alpha 4B NM", "Beta 4B NM"]
        normal = sorted(
            enumerate(titles),
            key=lambda pair: item_sort_key(pair[1], pair[0], compiled, ["title", "button"]),
        )
        self.assertEqual([title for _, title in normal], ["Alpha 4B NM", "Beta 4B NM", "Zoo"])
        last = sorted(
            enumerate(titles),
            key=lambda pair: item_sort_key(
                pair[1], pair[0], compiled, ["title"], "last"
            ),
        )
        self.assertEqual([title for _, title in last][-1], "Zoo")

    def test_migrate_old_config_and_resolve_alias(self) -> None:
        config = normalize_config(
            {
                "playlist_url_or_id": "https://www.youtube.com/playlist?list=PL123",
                "sort_order": ["song", "difficulty", "button", "level"],
                "dry_run": False,
                "max_moves_per_run": 10,
                "custom_note": "keep",
            }
        )
        self.assertEqual(config["playlists"][0]["id"], "PL123")
        self.assertEqual(
            config["playlists"][0]["sort_order"],
            ["title", "difficulty", "button", "level"],
        )
        self.assertEqual(config["active_playlist_id"], "PL123")
        self.assertFalse(config["dry_run"])
        self.assertEqual(config["custom_note"], "keep")
        context = resolve_rule(config, config["playlists"][0])
        self.assertEqual(context.rule_name, "DMRV")
        self.assertEqual(context.sort_order[0], "title")

    def test_format_parse_preview(self) -> None:
        text = format_parse(
            "Megingjord 4B NM/7 PERFECT PLAY【DJMAX RESPECT V】",
            DMRV_TEMPLATE,
        )
        self.assertIn("title=Megingjord", text)
        self.assertIn("level=7", text)


if __name__ == "__main__":
    unittest.main()
