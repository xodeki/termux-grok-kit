"""v0.2.5: ARIA-based forms (div role=radio / checkbox / listbox) and Trusted Types pages."""
import json
import unittest
from urllib.parse import unquote

from termux_grok import form

PROFILE = "name: Taro Yamada\nemail: taro@example.com"


def aria_schema():
    return form.sanitize_schema({"v": 1, "id": "s1", "fields": [
        {"ref": "f1", "tag": "input", "type": "text", "label": "Full name", "required": True},
        {"ref": "f2", "tag": "div", "type": "radio", "aria": True, "label": "Basic", "group": "Plan", "value": "Basic", "required": True},
        {"ref": "f3", "tag": "div", "type": "radio", "aria": True, "label": "Standard", "group": "Plan", "value": "Standard", "required": True},
        {"ref": "f4", "tag": "div", "type": "radio", "aria": True, "label": "Bank transfer", "group": "Payment method", "value": "Bank transfer", "required": True},
        {"ref": "f5", "tag": "select", "type": "select", "aria": True, "label": "Country / Region", "required": True, "value": "",
         "options": [{"value": "", "text": "Choose"}, {"value": "JP", "text": "Japan"}, {"value": "US", "text": "United States"}]},
        {"ref": "f6", "tag": "div", "type": "checkbox", "aria": True, "label": "I agree", "group": "Terms of use", "value": "I agree"},
        {"ref": "f7", "tag": "div", "type": "checkbox", "aria": True, "label": "Music", "group": "Interests", "value": "Music"},
    ]})


class AriaSchema(unittest.TestCase):
    def test_sanitize_keeps_aria_group_and_option_fields(self):
        s = aria_schema()
        f = {x["ref"]: x for x in s["fields"]}
        self.assertTrue(f["f2"]["aria"])
        self.assertEqual(f["f2"]["group"], "Plan")
        self.assertEqual(f["f2"]["value"], "Basic")
        self.assertEqual(f["f5"]["options"][1], {"value": "JP", "text": "Japan"})
        self.assertNotIn("aria", f["f1"])

    def test_grok_sees_the_aria_flag_and_is_told_what_it_means(self):
        msgs = form.build_messages(aria_schema(), PROFILE)
        self.assertIn('"aria": true', msgs[1]["content"])
        self.assertIn("ARIA-based forms", msgs[0]["content"])
        self.assertIn("never choose by guessing", msgs[0]["content"])

    def test_validate_radio_listbox_and_checkbox(self):
        reply = {"fills": [
            {"ref": "f1", "action": "set", "value": "Taro Yamada"},
            {"ref": "f3", "action": "check", "value": ""},
            {"ref": "f5", "action": "select", "value": "Japan"},          # by text -> the value JP
            {"ref": "f7", "action": "check", "value": ""},
        ], "unmapped": []}
        v = form.validate(aria_schema(), reply, PROFILE)
        self.assertEqual([(x["ref"], x["action"], x["value"]) for x in v.fills],
                         [("f1", "set", "Taro Yamada"), ("f3", "check", ""), ("f5", "select", "JP"), ("f7", "check", "")])
        self.assertEqual(v.rejected, [])
        # the required question nobody answered is listed once, by its question, and never filled
        self.assertEqual([(r, lab, why) for r, lab, why in v.needs if r == "f4"], [("f4", "Payment method", "no choice in the profile")])
        self.assertFalse(any(r in ("f2", "f3") for r, _, _ in v.needs))     # the Plan group has its choice

    def test_two_choices_in_one_aria_group_are_refused(self):
        reply = {"fills": [{"ref": "f2", "action": "check", "value": ""}, {"ref": "f3", "action": "check", "value": ""}], "unmapped": []}
        v = form.validate(aria_schema(), reply, PROFILE)
        self.assertEqual([x["ref"] for x in v.fills], ["f2"])
        self.assertEqual(v.rejected[0][2], "two choices for one radio group")

    def test_consent_checkbox_is_never_ticked_even_if_the_question_is_the_only_hint(self):
        reply = {"fills": [{"ref": "f6", "action": "check", "value": ""}], "unmapped": []}
        v = form.validate(aria_schema(), reply, PROFILE)
        self.assertEqual(v.fills, [])
        self.assertEqual(v.rejected[0][2], "consent / terms: tick it yourself")

    def test_listbox_placeholder_and_unknown_option_are_refused(self):
        for value in ("", "Choose", "Jap", "Narnia"):
            v = form.validate(aria_schema(), {"fills": [{"ref": "f5", "action": "select", "value": value}], "unmapped": []}, PROFILE)
            self.assertEqual(v.fills, [], value)
            self.assertEqual(v.rejected[0][2], "option not in the list", value)

    def test_a_radio_is_not_a_text_field_and_a_listbox_is_not_a_check_box(self):
        reply = {"fills": [{"ref": "f2", "action": "set", "value": "Taro Yamada"}, {"ref": "f5", "action": "check", "value": ""}], "unmapped": []}
        v = form.validate(aria_schema(), reply, PROFILE)
        self.assertEqual(v.fills, [])
        self.assertEqual([r[2] for r in v.rejected], ["wrong kind of field", "not a check box"])


class LoaderTrustedTypes(unittest.TestCase):
    TOK = "T" * 32

    def code(self):
        return unquote(form.build_loader(self.TOK, 8765)[len("javascript:"):])

    def test_policy_nonce_and_exceptions_are_handled(self):
        code = self.code()
        self.assertIn("trustedTypes.createPolicy('termux-grok',{createScript:I,createScriptURL:I})", code)
        self.assertIn("w.__tgZ=w.__tgZ||", code)                              # one policy, also on a second tap
        self.assertIn("Z.createScript(t)", code)                              # inline script text goes through the policy
        self.assertIn("Z.createScriptURL(u)", code)                           # so does the script tag URL
        self.assertIn("s.nonce=N()", code)                                    # the page's nonce, for nonce-based script-src
        self.assertIn("script[nonce]", code)
        self.assertIn("E.push('trusted types: '+e.name)", code)
        self.assertIn("E.push('script tag: '+e.name);return M();", code)      # a TypeError here used to die silently
        self.assertIn(".catch(function(e){E.push('loader: '+e);M();})", code)  # nothing in the fetch chain dies silently

    def test_still_fits_brave(self):
        l = form.build_loader(self.TOK, 8765)
        self.assertLess(len(l), form.BOOKMARK_LIMIT)
        self.assertLess(len(l) + 2 * l.count("'"), 5000)

    def test_core_has_aria_support(self):
        js = form.js_source()
        for s in ("[role=radio], [role=checkbox], [role=listbox]", "function ariaField", "function pickListbox",
                  "aria-checked", "the page did not take the click"):
            self.assertIn(s, js)
        # still never submits
        self.assertNotIn(".submit(", js)
        self.assertNotIn("requestSubmit", js)


if __name__ == "__main__":
    unittest.main()
