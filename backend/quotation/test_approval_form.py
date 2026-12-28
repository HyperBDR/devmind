import json
from copy import deepcopy
from unittest import TestCase

from quotation.services.approval_form import (
    FormError,
    build_form,
    map_form,
    normalize_definition,
    preview_values,
)


def widget(
    key, kind="input", *, name=None, required=True, stable=True, **attrs
):
    """Construct a widget using the documented Approval v4 wire fields."""
    return {
        "id": "widget_" + key,
        "name": name or key,
        "type": kind,
        "required": required,
        "custom_id": key if stable else "",
        **attrs,
    }


def provider_definition():
    """A minimal approved template with a multi-line product table."""
    return {
        "approval_name": "Quotation approval — QA",
        "status": "ACTIVE",
        "node_list": [
            {
                "name": "Review",
                "need_approver": False,
                "node_id": "demo-review",
                "node_type": "AND",
            }
        ],
        "form": json.dumps(widgets()),
    }


def widgets():
    return [
        widget("quote_no"),
        widget("revision", "number"),
        widget("customer_name"),
        widget(
            "currency", "radioV2", option=[{"text": "USD", "value": "opt-usd"}]
        ),
        widget(
            "grand_total", "amount", option={"currencyRange": ["USD", "EUR"]}
        ),
        widget(
            "items",
            "fieldList",
            children=[
                widget("product_name"),
                widget("description", "textarea", required=False),
                widget("quantity", "number"),
                widget("list_price", "number"),
                widget("discount_percent", "number"),
                widget("net_price", "number"),
                widget("line_total", "number"),
            ],
        ),
    ]


def normalize(rows, **updates):
    return normalize_definition(
        {**provider_definition(), "form": json.dumps(rows), **updates}
    )


class MappingTests(TestCase):
    def test_precise_payload_preserves_zeros_and_both_line_types(self):
        rows = widgets() + [
            widget("tax_amount", "number"),
            widget("deduction_amount", "number"),
        ]
        definition = normalize(rows)
        mapping, issues = map_form(definition)
        self.assertEqual(issues, [])
        result = build_form(definition, mapping, preview_values(), "ou_demo")
        by_id = {row["id"]: row for row in result}
        self.assertEqual(by_id["widget_currency"]["value"], "opt-usd")
        self.assertEqual(
            by_id["widget_grand_total"],
            {
                "type": "amount",
                "id": "widget_grand_total",
                "currency": "USD",
                "value": 109.35,
            },
        )
        self.assertEqual(by_id["widget_deduction_amount"]["value"], 0)
        lines = by_id["widget_items"]["value"]
        self.assertEqual(len(lines), 2)
        self.assertNotIn(
            "widget_description", {cell["id"] for cell in lines[1]}
        )
        self.assertIn(
            {"id": "widget_discount_percent", "type": "number", "value": 20},
            lines[0],
        )
        self.assertIn(
            {"id": "widget_net_price", "type": "number", "value": 1.25},
            lines[1],
        )
        source = preview_values()
        source["grand_total"] = "9999999999999999.99"
        with self.assertRaisesRegex(FormError, "invalid_value"):
            build_form(definition, mapping, source, "ou_demo")

    def test_free_form_line_uses_the_snapshot_description_as_its_label(self):
        definition = normalize(widgets())
        values = preview_values()
        values["items"][0].update(name=None, description="Manual licence")
        result = build_form(
            definition, map_form(definition)[0], values, "ou_demo"
        )
        first_line = result[-1]["value"][0]
        self.assertEqual(first_line[0]["value"], "Manual licence")
        self.assertEqual(first_line[1]["value"], "Manual licence")

    def test_custom_ids_and_history_win_over_names_but_detect_conflicts(self):
        rows = widgets()
        rows[2].update(custom_id="", name="客户公司")
        definition = normalize(rows)
        mapping, issues = map_form(definition)
        self.assertIn("required_mapping", {issue["code"] for issue in issues})
        self.assertEqual(mapping[2]["suggestions"], ["customer_name"])
        self.assertIsNone(mapping[2]["business_key"])
        selections = {"/widget_customer_name": "customer_name"}
        mapping, issues = map_form(definition, selections=selections)
        self.assertFalse(issues)
        original = {"definition": definition, "mapping": mapping}
        rows[2]["name"] = "Account company"
        rows[5]["children"].reverse()
        rows.reverse()
        current = normalize(rows)
        mapping, issues = map_form(current, original)
        self.assertFalse(issues)
        self.assertEqual(
            next(
                entry["business_key"]
                for entry in mapping
                if entry["path"] == "/widget_grand_total"
            ),
            "grand_total",
        )
        linked = dict(
            next(
                fields
                for fields in rows
                if fields["custom_id"] == "grand_total"
            )
        )
        index = rows.index(linked)
        rows[index] = dict(linked, name="税前金额")
        _, issues = map_form(normalize(rows), original)
        self.assertIn("semantic_conflict", {issue["code"] for issue in issues})
        rows[index] = dict(linked, custom_id="subtotal")
        _, issues = map_form(normalize(rows), original)
        self.assertIn("identity_changed", {issue["code"] for issue in issues})

    def test_rebuilt_stable_controls_and_optional_additions(self):
        old = normalize(widgets())
        previous = {"definition": old, "mapping": map_form(old)[0]}
        rows = widgets()
        rows[-1]["id"] = "rebuilt_table"
        rows[-1]["children"][0]["id"] = "rebuilt_product"
        rows += [
            widget("tax_rate", "number", required=False),
            widget("external", required=False, stable=False),
        ]
        normalized = normalize(rows)
        mapping, issues = map_form(normalized, previous)
        self.assertEqual(issues, [])
        self.assertIn("rebuilt_table/rebuilt_product", mapping[6]["path"])
        self.assertEqual(mapping[-2]["business_key"], "tax_rate")
        self.assertEqual(mapping[-1]["source"], "unmatched")
        rows += [widget("project", required=True, stable=False)]
        _, issues = map_form(normalize(rows), previous)
        self.assertIn("required_mapping", {issue["code"] for issue in issues})
        del rows[4]
        _, issues = map_form(normalize(rows), previous)
        self.assertTrue(
            any(issue.get("business") == "grand_total" for issue in issues)
        )

    def test_unsafe_table_changes_and_unknown_constraints_fail_closed(self):
        old = normalize(widgets())
        previous = {"definition": old, "mapping": map_form(old)[0]}
        rows = widgets()
        row = rows[-1]["children"].pop()
        rows.append(row)
        rows[0]["display_condition"] = {"conditions": [{"expressions": []}]}
        rows[4]["type"] = "date"
        _, issues = map_form(
            normalize(
                rows,
                node_list=[
                    {
                        "need_approver": True,
                        "name": "Select recipients",
                        "node_type": "CC_NODE",
                    }
                ],
            ),
            previous,
        )
        self.assertTrue(
            {
                "identity_changed",
                "unsupported_condition",
                "incompatible_type",
                "select_people",
            }
            <= {issue["code"] for issue in issues}
        )
        rows.append(deepcopy(rows[0]))
        with self.assertRaisesRegex(FormError, "duplicate_identity"):
            normalize(rows)

    def test_text_opt_in_and_mixed_currency_guard(
        self,
    ):
        rows = widgets()
        rows[-1] = widget("items", "textarea")
        definition = normalize(rows)
        mapping, issues = map_form(definition)
        self.assertTrue(issues)
        self.assertIsNone(mapping[-1]["business_key"])
        mapping, issues = map_form(
            definition, selections={"/widget_items": "items"}
        )
        self.assertEqual(issues, [])
        text = build_form(definition, mapping, preview_values(), "ou_demo")[
            -1
        ]["value"]
        self.assertIn("20.00%", text)
        self.assertIn("Support", text)
        definition = normalize(widgets())
        values = preview_values()
        values["items"][1]["currency"] = "EUR"
        with self.assertRaisesRegex(FormError, "line_currency_required"):
            build_form(definition, map_form(definition)[0], values, "ou_demo")


class LegacyTemplateTests(TestCase):
    def test_combined_controls_preserve_the_snapshot(self):
        rows = widgets()[2:] + [
            widget("quote_revision"),
            widget("validity_period", "dateInterval", value="YYYY-MM-DD"),
            widget("price_summary", "textarea"),
            widget("tax_summary", "textarea"),
            widget("terms_notes", "textarea"),
        ]
        definition = normalize(rows, form_widget_relation='{"groups":[]}')
        mapping, issues = map_form(definition)
        self.assertEqual(issues, [])
        values = preview_values()
        values.update(
            payment_terms="CIA",
            remarks_disclaimer="Demo",
            tax_calculation_mode="subtract",
        )
        controls = build_form(definition, mapping, values, "ou_demo")
        actual = {c["id"]: c["value"] for c in controls}
        self.assertEqual(actual["widget_quote_revision"], "QT-DEMO-R2 V2")
        period = actual["widget_validity_period"]
        self.assertEqual(period["interval"], 31)
        self.assertIn("USD 126.2500", actual["widget_price_summary"])
        self.assertIn("USD 101.25", actual["widget_price_summary"])
        self.assertIn("-USD 8.10", actual["widget_tax_summary"])
        self.assertIn("Demo", actual["widget_terms_notes"])
        values["expire_date"] = "2026-11-30"
        with self.assertRaises(FormError):
            build_form(definition, mapping, values, "ou_demo")

    def test_real_relations_and_missing_revision_still_block(self):
        rows = widgets()[2:] + [widget("quote_no")]
        for relation in ({"groups": [{}]}, '{"groups":[],"rules":[1]}'):
            definition = normalize(rows, form_widget_relation=relation)
            _, issues = map_form(definition)
            self.assertIn("linked_fields", [i["code"] for i in issues])
            self.assertIn("revision", [i.get("business") for i in issues])
