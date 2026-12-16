"""Check declared expectations against a single observation."""

from __future__ import annotations

from pydantic import BaseModel, Field

from autocruise.core.models import Observation
from autocruise.core.text import normalize_match_text
from autocruise.verification.audio import AudioCheckConfig, check_audio
from autocruise.verification.layout import LayoutCheckConfig, check_layout


class ScreenExpect(BaseModel):
    """Explicit screen condition used for preconditions (`guard`), `wait_for`, and `assert`."""

    app: str = ""
    all_id: list[str] = Field(default_factory=list)
    any_id: list[str] = Field(default_factory=list)
    not_id: list[str] = Field(default_factory=list)
    all_text: list[str] = Field(default_factory=list)
    any_text: list[str] = Field(default_factory=list)
    not_text: list[str] = Field(default_factory=list)
    min_elements: int = 0
    layout_check: LayoutCheckConfig | None = None
    audio_check: AudioCheckConfig | None = None

    def check(self, obs: Observation) -> tuple[bool, str | None]:
        """Verify whether `obs` satisfies this expectation (L0 + optional L1 layout check)."""
        if self.app and obs.current_app and obs.current_app != self.app:
            return False, f"app_mismatch(expected={self.app}, actual={obs.current_app})"

        if self.min_elements > 0 and len(obs.elements) < self.min_elements:
            return False, f"too_few_elements(expected>={self.min_elements}, actual={len(obs.elements)})"

        screen_ids = {el.id for el in obs.elements if el.id}

        for req_id in self.all_id:
            if req_id not in screen_ids:
                return False, f"missing_required_id({req_id!r})"

        if self.any_id and not any(opt_id in screen_ids for opt_id in self.any_id):
            return False, f"none_of_expected_ids_found({self.any_id!r})"

        for forb_id in self.not_id:
            if forb_id in screen_ids:
                return False, f"forbidden_id_present({forb_id!r})"

        screen_texts = [normalize_match_text(el.text) for el in obs.elements if el.text]

        def _present(needle: str) -> bool:
            if needle in screen_ids:
                return True
            norm_needle = normalize_match_text(needle)
            return any(norm_needle in t for t in screen_texts)

        for req in self.all_text:
            if not _present(req):
                return False, f"missing_required_text({req!r})"

        if self.any_text and not any(_present(opt) for opt in self.any_text):
            return False, f"none_of_expected_texts_found({self.any_text!r})"

        for forbidden in self.not_text:
            if _present(forbidden):
                return False, f"forbidden_text_present({forbidden!r})"

        if self.layout_check is not None:
            ok_layout, layout_issues = check_layout(obs, self.layout_check)
            if not ok_layout:
                return False, "; ".join(layout_issues)

        if self.audio_check is not None:
            ok_audio, audio_issues = check_audio(obs.audio, self.audio_check)
            if not ok_audio:
                return False, "; ".join(audio_issues)

        return True, None
