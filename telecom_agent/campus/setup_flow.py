"""Interactive school/account editors; no dependency installs or live logins."""
from __future__ import annotations

import re

from telecom_agent.campus.accounts import (
    LoginRepairChanged,
    account_settings,
    needs_school_login_repair,
    repair_school_login,
    save_account,
    school_choices,
    school_login_repair_snapshot,
)
from telecom_agent.campus.schools import School
from telecom_agent.i18n import t


def prepare_school_login(
    school: School, *, interactive: bool, read=None, say=None,
) -> School | None:
    """Pass through current/custom schools; explicitly confirm known-old repairs.

    ``read(prompt)`` defaults to input and ``say(message)`` to print. Returning
    None means login for this school must stop, including cancelled input.
    """
    if not needs_school_login_repair(school):
        return school
    read = read or input
    say = say or print
    if not interactive:
        say(t("onboarding.login_repair.interactive_required"))
        return None
    try:
        snapshot = school_login_repair_snapshot(school)
    except (EOFError, KeyboardInterrupt):
        say(t("onboarding.login_repair.cancelled"))
        return None
    except LoginRepairChanged:
        say(t("onboarding.login_repair.changed"))
        return None
    except Exception:
        say(t("onboarding.login_repair.invalid"))
        return None
    try:
        answer = read(t("onboarding.login_repair.prompt")).strip().casefold()
        if answer not in {"y", "yes", "o", "oui", "\u662f"}:
            say(t("onboarding.login_repair.cancelled"))
            return None
        repaired, backup = repair_school_login(school, snapshot)
    except (EOFError, KeyboardInterrupt):
        say(t("onboarding.login_repair.cancelled"))
        return None
    except LoginRepairChanged:
        say(t("onboarding.login_repair.changed"))
        return None
    except Exception:
        say(t("onboarding.login_repair.failed"))
        return None
    say(t("onboarding.login_repair.saved", backup=backup.name))
    return repaired


def later_configuration(say=print) -> None:
    say(t("onboarding.later", school_command="telecom-agent setup --school",
          email_command="telecom-agent setup --email"))


class _Cancelled(Exception):
    pass


class SchoolSetupFlow:
    def __init__(self, conversation):
        self.conversation = conversation
        self.say = conversation.say

    def _status(self) -> None:
        for row in school_choices():
            account = t("onboarding.state.saved" if row["account_configured"] else "onboarding.state.missing")
            email = t("onboarding.state.saved" if row["email_configured"] else "onboarding.state.missing")
            state = t("onboarding.state.supported" if row["supported"] else "onboarding.state.pending")
            self.say(t("onboarding.status", name=row["name"], account=account, email=email, state=state))

    def _read(self, message: str) -> str | None:
        from telecom_agent.setup_wizard import _classify_reply

        while True:
            self.say(message)
            answer = self.conversation.prompt()
            intent = _classify_reply(answer)
            if intent == "quit":
                raise _Cancelled
            if intent in {"help", "question"}:
                self.say(t("onboarding.controls"))
                later_configuration(self.say)
                continue
            if intent == "status":
                self._status()
                continue
            if intent == "skip":
                return None
            return answer

    def _yes(self, message: str) -> bool:
        from telecom_agent.setup_wizard import _classify_reply

        while True:
            answer = self._read(message)
            if not answer:
                return False
            if _classify_reply(answer) == "yes":
                return True
            self.say(t("onboarding.yes_no"))

    def _keep(self, kind: str, value: str) -> bool:
        while True:
            answer = self._read(t("onboarding.existing", kind=kind, value=value))
            if not answer or answer == "1":
                return True
            if answer == "2":
                return False
            self.say(t("onboarding.keep_or_edit"))

    def _select(self, *, additional: bool = False) -> str | None:
        rows = [row for row in school_choices() if not additional or row["id"] != "telecom-paris"]
        if not rows:
            self.say(t("onboarding.no_choices"))
            return None
        while True:
            for index, row in enumerate(rows, 1):
                state = t("onboarding.state.supported" if row["supported"] else "onboarding.state.pending")
                account = t("onboarding.state.saved" if row["account_configured"] else "onboarding.state.missing")
                self.say(t("onboarding.choice", index=index, name=row["name"], school=row["id"], state=state, account=account))
            answer = self._read(t("onboarding.select"))
            if not answer:
                return None
            for index, row in enumerate(rows, 1):
                if answer in {str(index), row["id"]}:
                    return row["id"]
            self.say(t("onboarding.invalid_selection"))

    def _campus_fields(self, current: dict) -> dict | None:
        username, password = current["school_username"], current["school_password"]
        if username and password and self._keep(t("onboarding.school_account"), username):
            return {}
        while True:
            answer = self._read(t("onboarding.username", current=username or t("onboarding.state.missing")))
            if answer is None:
                return None
            new_username = answer.strip() or username
            if new_username:
                break
            self.say(t("onboarding.username_required"))
        new_password = self.conversation._read_password_confirmed(t("setup.password.school"))
        if not new_password and (not password or new_username != username):
            self.say(t("onboarding.account_not_saved"))
            return None
        return {"school_username": new_username, "school_password": new_password}

    def _mail_fields(self, current: dict) -> dict:
        address, password = current["email_username"], current["email_password"]
        if address and password and self._keep(t("onboarding.mailbox"), address):
            return {}
        self.say(t("onboarding.email_optional"))
        while True:
            answer = self._read(t("onboarding.email_address", current=address or t("onboarding.state.missing")))
            if not answer:
                return {}
            address_new = answer.strip()
            if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", address_new):
                break
            self.say(t("onboarding.email_invalid"))
        new_password = self.conversation._read_password_confirmed(t("setup.password.email"))
        if not new_password and (not password or address_new != address):
            self.say(t("onboarding.email_not_saved"))
            return {}
        return {"email_username": address_new, "email_password": new_password}

    def edit(self, school_id: str | None = None, email_only: bool = False) -> bool:
        try:
            school_id = school_id or self._select()
            if not school_id:
                return True
            row = next((item for item in school_choices() if item["id"] == school_id), None)
            if row is None:
                self.say(t("onboarding.unknown_school", school=school_id))
                self.conversation.exit_code = 2
                return False
            self.say(t("onboarding.editing", name=row["name"]))
            if not row["supported"]:
                self.say(t("onboarding.unsupported"))
            current = account_settings(school_id)
            updates = {} if email_only else self._campus_fields(current)
            if updates is None:
                return True
            updates.update(self._mail_fields(current))
            enable = False
            if not email_only and row["supported"] and not row["enabled"]:
                enable = self._yes(t("onboarding.enable", name=row["name"]))
            if updates or enable:
                save_account(school_id, **updates, enable=enable)
                self.say(t("onboarding.saved" if row["supported"] else "onboarding.saved_pending", name=row["name"]))
            else:
                self.say(t("onboarding.unchanged"))
            return True
        except _Cancelled:
            return self.conversation.quit_setup()
        except (OSError, ValueError):
            self.say(t("onboarding.save_failed"))
            self.conversation.exit_code = 1
            return False

    def offer_additional(self, *, show_later: bool = True) -> bool:
        try:
            while self._yes(t("onboarding.add_another")):
                school_id = self._select(additional=True)
                if school_id is None:
                    break
                if not self.edit(school_id):
                    return False
            if show_later:
                later_configuration(self.say)
            return True
        except _Cancelled:
            return self.conversation.quit_setup()
