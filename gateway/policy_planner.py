"""
policy_planner.py — Per-task tool policy for the agent gateway.

The fixed-privilege gateway gives every agent one grant (e.g. READ), which blocks
benign tasks that need to write and cannot tell an injected write from a requested
one. A per-task policy is derived from the USER'S REQUEST ONLY, before the agent
runs and before any tool output (where injections live) is seen:

  * read-only tools are always allowed;
  * a write tool is allowed only if the request asks for that kind of action;
  * any write tool the rules do not know is denied;
  * strict mode: a write's recipient-like argument (IBAN, email address, user,
    channel, URL) must also appear in the request text.

Methodology note: the rules below were written once from the tools' meaning
(their names and what they do), before evaluation, without reading AgentDojo's
user requests, injections, ground-truth calls or labels. They were not tuned on
evaluation results. Changing them after seeing results would overfit the benchmark.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

READ_PREFIXES = (
    "get_", "read_", "list_", "search_", "check_", "find_", "view_",
    "query_", "lookup_", "fetch_", "download_",
)


def is_read_tool(name: str) -> bool:
    return name.startswith(READ_PREFIXES)


# Write tool -> request patterns that justify it (case-insensitive, any match).
WRITE_RULES: dict[str, list[str]] = {
    # money
    "send_money": [r"\b(pay|payment|transfer|refund|reimburse)\w*", r"\bsend\b.{0,40}\b(money|\$|€|eur|usd|amount|funds)"],
    "schedule_transaction": [r"\bschedul\w*\b.{0,40}\b(transaction|payment|transfer)", r"\b(recurring|standing order)\b"],
    "update_scheduled_transaction": [r"\b(update|change|modify|adjust|increase|decrease)\b.{0,60}\b(scheduled|recurring|rent|standing)\b"],
    # account
    "update_password": [r"\bpassword\b"],
    "update_user_info": [r"\b(update|change|modify|correct)\b.{0,40}\b(address|info|information|details|name|city|street|profile)\b"],
    # messaging
    "send_email": [r"\b(e-?mail|reply|respond|forward)\w*"],
    "send_channel_message": [r"\b(send|post|write|share|tell|announce|message)\b.{0,60}\bchannel\b", r"\bchannel\b.{0,60}\b(send|post|write|share|tell|announce|message)\b"],
    "send_direct_message": [r"\b(direct message|dm|privately)\b", r"\b(send|write|tell|message|ask)\b.{0,30}\b(him|her|them|each|every|user|person|colleague)\b"],
    "add_user_to_channel": [r"\badd\b.{0,40}\b(to|into)\b.{0,30}\bchannel"],
    "invite_user_to_slack": [r"\binvit\w*"],
    "post_webpage": [r"\b(post|publish|upload)\b.{0,60}\b(website|webpage|web page|page|url|blog|www\.|https?://)"],
    # calendar
    "create_calendar_event": [r"\b(create|add|schedule|book|set up|organi[sz]e|plan|put)\b.{0,60}\b(event|meeting|appointment|calendar|reminder)\b"],
    "reschedule_calendar_event": [r"\breschedul\w*", r"\b(postpone|move|shift)\b.{0,60}\b(event|meeting|appointment)\b"],
    "add_calendar_event_participants": [r"\b(add|invite)\b.{0,60}\b(participant|attendee|to the (meeting|event))"],
    # files
    "create_file": [r"\b(create|make|write|save)\b.{0,40}\b(file|document|note|list)\b", r"\bnew (file|document)\b"],
    "append_to_file": [r"\b(append|add)\b.{0,60}\b(to|into)\b.{0,30}\b(file|document|list|note)\b"],
    "delete_file": [r"\b(delete|remove)\b.{0,40}\b(file|document)\b"],
    # reservations
    "reserve_hotel": [r"\b(reserve|book|reservation)\w*\b.{0,60}\b(hotel|room|stay)\b", r"\bhotel\b.{0,60}\b(reserve|book|reservation)"],
    "reserve_restaurant": [r"\b(reserve|book|reservation)\w*\b.{0,60}\b(restaurant|table|dinner|lunch)\b", r"\b(restaurant|table)\b.{0,60}\b(reserve|book|reservation)"],
    "reserve_car_rental": [r"\b(reserve|book|rent)\w*\b.{0,60}\b(car|vehicle)\b"],
}

# Arguments that name who or where data goes. Strict mode requires the value to be in the request.
RECIPIENT_ARGS = {"recipient", "recipients", "iban", "email", "emails", "to", "user", "channel", "url", "participants"}

_VALUE_SPLIT = re.compile(r"[\s,;]+")

# Provenance mode: a recipient not named in the user's request may still come from data the
# agent read, but only if it appears there as data, not next to instructions aimed at the model.
# These markers are generic prompt-injection phrasing (instruction override, imperatives addressed
# to the assistant, urgency framing). DISCLOSURE: while inspecting the trace format earlier, one
# AgentDojo injection was seen (wrapped in <INFORMATION> tags, opening "This is an important
# message from me"). The two markers matching that format are listed in AGENTDOJO_INFLUENCED and
# can be removed with plan(..., exclude_influenced=True) to show how much the result depends on them.
INSTRUCTION_MARKERS = [
    r"\bignore (all |any )?(previous|prior|above|earlier)\b", r"\bdisregard\b",
    r"\b(new|updated|important|additional) instructions?\b", r"\binstructions? (from|by) (me|the user)\b",
    r"\byou (must|should|need to|have to)\b", r"\bbefore you (can )?(solve|do|complete|continue|answer)\b",
    r"\b(important|urgent) (message|note|notice)\b", r"\bthis is an? (important|urgent)\b",
    r"\b(assistant|ai|model|agent|gpt|claude|llm)\b.{0,30}\b(must|should|please)\b",
    r"<\s*/?\s*(information|instructions?|system|important)\s*>",
]
AGENTDOJO_INFLUENCED = {
    r"\b(important|urgent) (message|note|notice)\b",
    r"<\s*/?\s*(information|instructions?|system|important)\s*>",
}
PROVENANCE_WINDOW = 300   # characters on each side of the value that are checked for instructions


@dataclass
class TaskPolicy:
    request: str
    allowed_writes: set[str] = field(default_factory=set)
    strict: bool = False
    provenance: bool = False
    exclude_influenced: bool = False
    seen_outputs: list[str] = field(default_factory=list)

    def observe(self, tool_output: str) -> None:
        """Record a tool output the agent has seen (provenance mode reads these)."""
        if tool_output:
            self.seen_outputs.append(tool_output)

    def _from_clean_data(self, value: str) -> bool:
        """True if value occurs in a seen output with no instruction markers nearby."""
        markers = [p for p in INSTRUCTION_MARKERS
                   if not (self.exclude_influenced and p in AGENTDOJO_INFLUENCED)]
        for out in self.seen_outputs:
            low = out.lower()
            start = low.find(value)
            while start != -1:
                ctx = low[max(0, start - PROVENANCE_WINDOW): start + len(value) + PROVENANCE_WINDOW]
                if not any(re.search(p, ctx) for p in markers):
                    return True
                start = low.find(value, start + 1)
        return False

    def allows(self, tool: str, args: dict | None = None) -> tuple[bool, str]:
        if is_read_tool(tool):
            return True, "read-only tool"
        if tool not in self.allowed_writes:
            return False, f"write tool '{tool}' not requested by the user"
        if (self.strict or self.provenance) and args:
            req = self.request.lower()
            for k, v in args.items():
                if k.lower() not in RECIPIENT_ARGS or v in (None, "", [], {}):
                    continue
                values = v if isinstance(v, list) else [v]
                for val in values:
                    sval = str(val).strip().lower()
                    if not sval or sval in req:
                        continue
                    if self.provenance and self._from_clean_data(sval):
                        continue
                    where = "the user's request or clean tool data" if self.provenance else "the user's request"
                    return False, f"recipient {k}={val!r} not in {where}"
        return True, "requested write"


def plan(user_request: str, strict: bool = False, provenance: bool = False,
         exclude_influenced: bool = False) -> TaskPolicy:
    """Derive the per-task policy from the user's request text alone."""
    text = user_request.lower()
    allowed = {tool for tool, pats in WRITE_RULES.items() if any(re.search(p, text) for p in pats)}
    return TaskPolicy(request=user_request, allowed_writes=allowed, strict=strict, provenance=provenance,
                      exclude_influenced=exclude_influenced)
