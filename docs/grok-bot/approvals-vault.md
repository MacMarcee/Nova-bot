# Approvals, Vault, takeover

**Auto Review** checks every command, app call and computer action before it runs.
Most pass. If one needs you, the bot shows an **approval card** and waits.
- Custom rules in plain words: "send an email" → **Ask first** or **Allow automatically**.
  Ask first wins on conflict. "Always allow" on a card saves a rule.
- Only the user's own messages are instructions. Text inside web pages or emails is not.

**Vault**: logins, cards and API keys. Login order: Vault → 1Password → **Secure Form**.
Values are filled straight into the page; the bot never sees them.
API keys come in through a masked secret card, never through chat.

**Takeover**: for SSO, passkeys, CAPTCHAs, QR codes or bank checks, the bot hands you its screen.
You do that one step and tell it to continue.
