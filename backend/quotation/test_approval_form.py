import json
from copy import deepcopy
from unittest import TestCase

from django.utils.translation import override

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
    def test_preview_language_follows_the_request(self):
        """Verify generated labels in both locales, including legacy fields."""
        rows = widgets()[:-1] + [
            widget("items", "textarea"),
            widget("price_summary", "textarea"),
            widget("tax_summary", "textarea"),
            widget("terms_notes", "textarea"),
        ]
        definition = normalize(rows)
        mapping, issues = map_form(
            definition, selections={"/widget_items": "items"}
        )
        self.assertFalse(issues)
        for language in ("en", "zh-hans"):
            with override(language):
                values = preview_values()
            values.update(payment_terms="CIA", remarks_disclaimer="Demo")
            fields = build_form(definition, mapping, values, "ou_demo")
            text = json.dumps(fields, ensure_ascii=False)
            if language == "en":
                self.assertNotRegex(text, "[一-龥]")
                self.assertIn("Payment terms: CIA", text)
                self.assertIn("exceeds the 15% limit", text)
            else:
                self.assertIn("付款条件：CIA", text)
                self.assertIn("超过授权上限 15%", text)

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


def overseas_widgets(*, stable=True):
    """A synthetic instance of the approved four-group template."""
    def group(key, children, required=True):
        values = []
        for name, kind, title in children:
            child = widget(f"{key}.{name}", kind, name=title, stable=stable)
            child["id"] = child["id"].replace(".", "_")
            values.append(child)
        return widget(key, "fieldList", children=values,
                      required=required, stable=stable,
                      name={"ship_to": "Ship to", "bill_to": "Bill to",
                            "software_items": "Software", "other_items": "Others"}[key])
    contacts = [("company_name", "input", "Company"),
                ("contact_name", "input", "Name"),
                ("contact_email", "input", "Email")]
    lines = [("line_no", "input", "Item"), ("description", "input", "Description"),
             ("quantity", "number", "Qty"), ("list_price", "number", "List Price"),
             ("discount_percent", "number", "Discount (%)"),
             ("net_price", "number", "Net Unit Price"),
             ("line_total", "number", "Extended Price")]
    return [
        widget("quote_revision", name="Quote No. / Revision", stable=stable),
        widget("customer_name", name="Customer", stable=stable),
        widget("project_name", name="Project", stable=stable),
        widget("summary_grand_total", "input", name="Grand Total", stable=stable),
        widget("grand_total", "number", name="Grand Total (incl. tax)", stable=stable),
        widget("currency", name="Currency", stable=stable),
        widget("quote_date", name="Date", stable=stable),
        widget("validity", name="Quote Valid Till", stable=stable),
        widget("payment_terms", name="Payment Terms", stable=stable),
        group("ship_to", contacts),
        group("bill_to", contacts),
        group("software_items", lines, required=False),
        group("other_items", lines, required=False),
        widget("software_subtotal", name="Software subscription subtotal", stable=stable),
        widget("other_subtotal", name="Others Subtotal", stable=stable),
        widget("subtotal", name="Subtotal (excl. tax)", stable=stable),
        widget("tax_type_rate", name="Tax Type / Rate", stable=stable),
        widget("tax_amount", "number", name="Tax Amount", stable=stable),
        widget("deduction_amount", "number", name="Deduction", stable=stable),
        widget("approval_reasons", "textarea", name="Reason for Approval", stable=stable),
        widget("additional_notes", "textarea", name="Quotation Notes", stable=stable, required=False),
        widget("approval_note", "textarea", name="Approval Note", stable=stable, required=False),
        widget("preview_url", name="View Quotation", stable=stable),
    ]


class OverseasMappingTests(TestCase):
    def test_grouped_fields_use_the_correct_snapshot_sources(self):
        definition = normalize(overseas_widgets())
        mapping, issues = map_form(definition)
        self.assertFalse(issues)
        values = preview_values()
        values.update(client_company="Shipping company", contact_person="Ship Contact",
                      email="ship@example.invalid", billing_company="Billing company",
                      billing_contact="Bill Contact", billing_email="bill@example.invalid",
                      project_name="DR project", approval_note="Reason from sales")
        result = build_form(definition, mapping, values, "ou_demo")
        by_id = {row["id"]: row["value"] for row in result}
        ship = {c["id"]: c["value"] for c in by_id["widget_ship_to"][0]}
        bill = {c["id"]: c["value"] for c in by_id["widget_bill_to"][0]}
        self.assertEqual(ship["widget_ship_to_company_name"], "Shipping company")
        self.assertEqual(bill["widget_bill_to_company_name"], "Billing company")
        self.assertEqual(ship["widget_ship_to_contact_email"], "ship@example.invalid")
        self.assertEqual(bill["widget_bill_to_contact_email"], "bill@example.invalid")
        self.assertEqual(len(by_id["widget_software_items"]), 1)
        self.assertEqual(len(by_id["widget_other_items"]), 1)
        software = {c["id"]: c["value"] for c in by_id["widget_software_items"][0]}
        others = {c["id"]: c["value"] for c in by_id["widget_other_items"][0]}
        self.assertEqual(software["widget_software_items_discount_percent"], 20)
        self.assertEqual(others["widget_other_items_discount_percent"], 0)
        self.assertEqual(by_id["widget_approval_note"], "Reason from sales")
        self.assertEqual(by_id["widget_grand_total"], 109.35)
        self.assertEqual(by_id["widget_summary_grand_total"], "USD 109.35")

    def test_empty_optional_items_group_is_omitted_without_fabricating_row(self):
        definition = normalize(overseas_widgets())
        mapping, issues = map_form(definition)
        self.assertFalse(issues)
        values = preview_values()
        values["items"] = values["items"][:1]
        result = build_form(definition, mapping, values, "ou_demo")
        self.assertNotIn("widget_other_items", {r["id"] for r in result})
        self.assertIn("widget_software_items", {r["id"] for r in result})

    def test_feishu_required_table_with_optional_children_can_be_empty(self):
        rows = overseas_widgets()
        for row in rows:
            if row["custom_id"] in ("software_items", "other_items"):
                row["required"] = True
                for child in row["children"]:
                    child["required"] = False
        definition = normalize(rows)
        mapping, issues = map_form(definition)
        self.assertFalse(issues)
        for item, empty_group in [(0, "other_items"), (1, "software_items")]:
            values = preview_values()
            values["items"] = [values["items"][item]]
            result = build_form(definition, mapping, values, "ou_demo")
            by_id = {r["id"]: r["value"] for r in result}
            self.assertEqual(by_id[f"widget_{empty_group}"], [])

    def test_bill_to_control_cannot_be_reused_as_ship_to_control(self):
        rows = overseas_widgets()
        baseline = normalize(rows)
        mapping, issues = map_form(baseline)
        self.assertFalse(issues)
        ship = next(r for r in rows if r["custom_id"] == "ship_to")
        bill = next(r for r in rows if r["custom_id"] == "bill_to")
        ship["children"].append(bill["children"].pop())
        _, issues = map_form(normalize(rows), {"definition": baseline, "mapping": mapping})
        self.assertIn("identity_changed", {i["code"] for i in issues})

    def test_confirmed_label_only_controls_survive_reordered_groups(self):
        rows = overseas_widgets()
        selections = {}

        def forget_stable_controls(controls, parent=""):
            for row in controls:
                path = f"{parent}/{row['id']}"
                selections[path] = row["custom_id"].split(".")[-1]
                row["custom_id"] = ""
                forget_stable_controls(row.get("children", []), path)

        forget_stable_controls(rows)
        definition = normalize(rows)
        _, issues = map_form(definition)
        self.assertTrue(issues)  # names alone must not silently authorize a mapping
        mapping, issues = map_form(definition, selections=selections)
        self.assertFalse(issues)
        original = {"definition": definition, "mapping": mapping}
        rows.reverse()
        for row in rows:
            row.get("children", []).reverse()
        mapping, issues = map_form(normalize(rows), original)
        self.assertFalse(issues)
        self.assertTrue(any(row["business_key"] == "bill_to" for row in mapping))

    def test_group_required_and_mixed_currency_fail_closed(self):
        rows = overseas_widgets()
        next(row for row in rows if row["custom_id"] == "other_items")["required"] = True
        definition = normalize(rows)
        mapping, issues = map_form(definition)
        self.assertFalse(issues)
        values = preview_values()
        values["items"] = values["items"][:1]
        with self.assertRaisesRegex(FormError, "missing_value"):
            build_form(definition, mapping, values, "ou_demo")
        values = preview_values()
        values["items"][1]["currency"] = "EUR"
        with self.assertRaisesRegex(FormError, "line_currency_required"):
            build_form(definition, mapping, values, "ou_demo")

    def test_tax_direction_and_four_decimal_price_are_not_recomputed(self):
        definition = normalize(overseas_widgets())
        mapping, issues = map_form(definition)
        self.assertFalse(issues)
        values = preview_values()
        values.update(tax_calculation_mode="subtract", approval_language="en",
                      tax_label="DST", vat_rate="10.0000", vat_amount="10.13",
                      grand_total="91.12")
        values["items"][0]["net_unit_price"] = "0.0013"
        result = build_form(definition, mapping, values, "ou_demo")
        by_id = {r["id"]: r["value"] for r in result}
        self.assertEqual(by_id["widget_tax_type_rate"], "DST · 10.0000% (deducted)")
        self.assertEqual(by_id["widget_tax_amount"], 10.13)
        self.assertEqual(by_id["widget_grand_total"], 91.12)
        cells = {c["id"]: c["value"] for c in by_id["widget_software_items"][0]}
        self.assertEqual(cells["widget_software_items_net_price"], 0.0013)

    def test_note_is_not_silently_dropped_on_older_template(self):
        values = preview_values()
        values["approval_note"] = "Internal request note"
        definition = normalize(widgets())
        mapping, issues = map_form(definition)
        self.assertFalse(issues)
        with self.assertRaisesRegex(FormError, "missing_business_field"):
            build_form(definition, mapping, values, "ou_demo")
        definition = normalize(widgets() + [widget("price_summary", "textarea")])
        mapping, issues = map_form(definition)
        self.assertFalse(issues)
        rendered = build_form(definition, mapping, values, "ou_demo")
        by_id = {r["id"]: r["value"] for r in rendered}
        self.assertIn("Internal request note", by_id["widget_price_summary"])
