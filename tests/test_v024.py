"""v0.2.4: the loader on strict-CSP pages (no eval, no request to 127.0.0.1)."""
import unittest
from urllib.parse import unquote

from termux_grok import form

TOK = "K" * 32


def loader_code() -> str:
    return unquote(form.build_loader(TOK, 8765)[len("javascript:"):])


class LoaderStrictCsp(unittest.TestCase):
    def test_inline_script_fallback_when_eval_is_blocked(self):
        code = loader_code()
        self.assertIn("new Function('B',c)", code)
        # second way to run the code: an inline <script> element (needs only 'unsafe-inline', not 'unsafe-eval')
        self.assertIn("s.textContent='window.__tgR=1;(function(B){'+c+", code)
        self.assertIn("inline script: blocked", code)          # said in the panel when that is refused too
        self.assertIn("delete w.__tgB", code)                   # nothing is left on window

    def test_panel_points_to_the_bridge_tab_on_csp_pages(self):
        code = loader_code()
        self.assertIn("CSP blocked (connect|default)-src", code)
        self.assertIn("CSP blocks localhost: tap Bridge tab", code)
        self.assertIn("Eval and inline scripts are blocked here: use screen do", code)

    def test_paste_code_uses_a_text_box_not_prompt(self):
        code = loader_code()
        self.assertNotIn("prompt(", code)                       # prompt() cut a long paste at about 5,000 characters
        self.assertIn("createElement('textarea')", code)
        self.assertIn("bad signature, not run ('+t.length+' chars)", code)   # a cut paste shows its length

    def test_still_short_enough_for_brave(self):
        l = form.build_loader(TOK, 8765)
        self.assertLess(len(l), form.BOOKMARK_LIMIT)
        self.assertLess(len(l) + 2 * l.count("'"), 5000)       # even if Brave writes ' as %27
        self.assertTrue(all(33 <= ord(c) < 127 for c in l))

    def test_code_served_to_the_loader_is_unchanged(self):
        # the loader change must not touch the signed / served program or the token handling
        self.assertNotIn(TOK, form.page_js(None, 0))
        self.assertTrue(form.signed_code(TOK).startswith(form.CODE_PREFIX))


if __name__ == "__main__":
    unittest.main()
