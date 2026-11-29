# The computer

- One persistent cloud computer **per user**, shared by all of that user's bots.
  It has a browser, a command line and a filesystem.
- It keeps working when your laptop is closed. Files, logins and browser sessions persist between tasks.
- **Each bot gets its own screen**, so bots work in parallel. One computer-use task per screen at a time.
  Screens are work surfaces, not security boundaries.
- Shared: cookies and sessions, files, CLI credentials. One bot can continue from another bot's files.
- Users are isolated by a dedicated Firecracker microVM each (own kernel, memory, devices).
- You can watch any screen live and **take control** of it.
- Reported specs (asked from inside the bot): Debian 13, 8 vCPU, ~15 GB RAM, 128 GB disk, no GPU, runs in a container.
