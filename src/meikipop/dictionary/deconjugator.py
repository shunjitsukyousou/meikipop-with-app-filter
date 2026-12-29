# deconjugator.py
from dataclasses import dataclass, field
from typing import Set

MAX_DECONJ_ITERATIONS = 10

@dataclass(frozen=True)
class Form:
    text: str
    process: tuple = field(default_factory=tuple)
    tags: tuple = field(default_factory=tuple)

    def __repr__(self):
        return f"Form(text='{self.text}', process={self.process}, tags={self.tags})"

# Rule types that may be applied to a form that has no tags yet
STARTER_RULE_TYPES = frozenset({'stdrule', 'rewriterule', 'onlyfinalrule', 'contextrule'})


def _as_list(value) -> list:
    return value if isinstance(value, list) else [value]


class Deconjugator:
    def __init__(self, rules: list[dict]):
        self.rules = [r for r in rules if isinstance(r, dict)]

        # Rules are flattened into single-ending tuples and indexed by the last
        # character of their conjugated ending, so a form is only tested against
        # rules that could match it instead of against every rule.
        self._rules_by_last_char: dict[str, list[tuple]] = {}
        self._rules_without_ending: list[tuple] = []
        for rule in self.rules:
            self._index_rule(rule)

    def _index_rule(self, rule: dict):
        rule_type = rule.get('type')
        if not rule_type or rule_type == 'substitution':
            return
        if 'dec_end' not in rule or 'con_end' not in rule:
            return

        dec_ends = _as_list(rule['dec_end']) or ['']
        con_ends = _as_list(rule['con_end']) or ['']
        dec_tags = _as_list(rule.get('dec_tag')) or [None]
        con_tags = _as_list(rule.get('con_tag')) or [None]
        detail = rule.get('detail', '')

        # Shorter lists are cycled to the length of dec_end
        for i, dec_end in enumerate(dec_ends):
            con_end = con_ends[i % len(con_ends)]
            flat_rule = (rule_type, con_end, con_tags[i % len(con_tags)],
                         dec_end, dec_tags[i % len(dec_tags)], detail)
            if con_end:
                self._rules_by_last_char.setdefault(con_end[-1], []).append(flat_rule)
            else:
                self._rules_without_ending.append(flat_rule)

    def deconjugate(self, text: str) -> Set[Form]:
        clean_text = text.strip()
        if not clean_text:
            return set()

        processed: Set[Form] = set()
        novel: Set[Form] = {Form(text=clean_text)}

        for _ in range(MAX_DECONJ_ITERATIONS):
            if not novel:
                break
            new_novel: Set[Form] = set()
            for form in novel:
                new_novel.update(self._apply_rules(form))
            processed |= novel
            novel = new_novel - processed

        return processed

    def _apply_rules(self, form: Form) -> list[Form]:
        """Return every form reachable from `form` by applying a single rule."""
        text, tags = form.text, form.tags
        results = []

        for candidates in (self._rules_by_last_char.get(text[-1:], ()), self._rules_without_ending):
            for rule_type, con_end, con_tag, dec_end, dec_tag, detail in candidates:
                if tags:
                    if rule_type == 'onlyfinalrule' or tags[-1] != con_tag:
                        continue
                elif rule_type not in STARTER_RULE_TYPES:
                    continue

                if not text.endswith(con_end):
                    continue
                if rule_type == 'rewriterule' and text != con_end:
                    continue

                results.append(Form(
                    text=text[:len(text) - len(con_end)] + dec_end,
                    process=form.process + (detail,),
                    tags=tags[:-1] + ((dec_tag,) if dec_tag is not None else ()),
                ))

        return results
