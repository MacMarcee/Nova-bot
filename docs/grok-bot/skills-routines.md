# Skills and routines

**Skill** = reusable instructions: when to use it, inputs and access, steps,
how to check the result, what to return, what needs approval.
One private skill library shared by all bots. Skills can be taught by demonstration
(recording up to 10 minutes of screen work).

**Routine** = one bot + a workflow + when to run it.
- Schedule in plain words ("every weekday at 8:00 AM"), in the user's time zone.
  A new routine waits for its next slot; **Test** runs it now.
- Triggers: Slack (mention, phrase, reaction), GitHub, Linear, Sentry, PagerDuty,
  email to the bot's own address, or a webhook.
- Webhook: `POST <url>` with `Authorization: Bearer <key>`; the JSON body goes to the bot.
  `200` = run started, not finished.
- Only new events count. Keep triggers narrow.

Advice: do it once, make it reliable, save it as a skill, then automate it.
