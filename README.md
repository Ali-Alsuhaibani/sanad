<img src="logo.svg" alt="Sanad logo" width="160">

# Sanad (سند): Maintenance Work Orders

*Sanad* is Arabic for a support you can rely on, and also for a written record. The logo is the word سند drawn as a spanner, with a nut for the dot, above a safety stripe. The D of SANAD is a nut too.

A web app for reporting machine faults in a factory and tracking each repair. A worker can write or say what happened in Arabic or English, and the app fills in the form for them to check.

![The work orders, with the most urgent first](pictures/work-orders.png)

## From a report to a finished repair

**1. Someone reports a fault in their own words.** The example says: "Pump number 3 in the factory stopped, and a worker was hurt." Sanad fills in the yellow fields. The report does not mention property damage, so that question stays empty for the person to answer.

<img src="pictures/report.png" alt="An Arabic report, and the form that Sanad filled in from it" width="640">

**2. Sanad checks if the fault is already known.** If the machine has an open order, the person says if it is the same fault. This helps to keep one order for each problem.

<img src="pictures/same-fault.png" alt="Sanad asks if this is the same fault as an open order" width="420">

**3. A technician repairs it, and every change is kept.** The history shows who changed what, when and why.

<img src="pictures/history.png" alt="An order with its details and its history" width="640">

**4. Everyone can see which machines have a problem.** The stopped ones stand out.

![The machines with open faults, and their state](pictures/machines.png)

The pages also fit a screen as small as a phone:

![Three pages at the size of a phone](pictures/phone.png)

## Requirements

- Everyone logs in. What they can do depends on their role.
- A report covers the machine, location, fault, priority, whether the machine stopped, injuries and property damage.
- The form can be filled by hand, from written text or by speech.
- The person always checks the form before sending. The app never guesses about injuries.
- A fault with injuries is always urgent, and nobody can lower its priority.
- Every change to a fault is recorded: who, when, the old value and the new one.
- People can correct their own report until a repair starts. A supervisor can correct any report, and only a supervisor can remove an injury. A reason is always needed.
- Five wrong passwords lock the username for 15 minutes.
- If the machine already has an open fault, the app shows it and asks if it is the same one. Joining a report never removes an injury or lowers the priority.
- [Thiqa](https://github.com/Ali-Alsuhaibani/thiqa) watches the machines and their sensors, and opens faults here without a person. The same problem is never opened twice, and if it gets worse, the fault becomes urgent.
- The **Machines** page shows every machine that has an open fault, with its state. The ones that need someone come first.
- The orders can be searched, and filtered to the urgent ones, the stopped machines or the open repairs.
- A fault moves only from `new` to `in_progress` to `done`.

| | Technician | Engineer | Supervisor |
|---|---|---|---|
| Report a fault | Yes | Yes | Yes |
| Start and finish repairs | Yes | Yes | Yes |
| Change priority | No | Yes | Yes |
| Correct a report | Own, while new | Own, while new | Any |
| Add accounts, and edit or deactivate them | No | No | Yes |

The supervisor adds people and gives each one a role:

![The team accounts](pictures/team.png)

## Design

```mermaid
flowchart LR
    A[Dashboard<br>HTML + JavaScript] -->|HTTP / JSON| B[API<br>FastAPI]
    I[Thiqa<br>watches the sensors] -->|HTTP with a key| B
    B --> C[(SQLite)]
    G[Claude Desktop] -->|MCP| H[mcp_server.py] -->|HTTP, as the person who allowed it| B
    B --> D{API key set?}
    D -->|Yes| E[Claude API]
    D -->|No, or the call fails| F[Keyword rules]
```

| File | Purpose |
|---|---|
| `main.py` | Fault API and pages |
| `auth.py` | Accounts, sessions and roles |
| `history.py` | Records every change to a fault |
| `extract.py` | Turns a written report into form fields |
| `thiqa.py` | Opens faults from the reports of Thiqa |
| `machines.py` | The machines that have open faults, with their state |
| `mcp_server.py` | Lets Claude Desktop report and track faults |
| `duplicates.py` | Finds open faults that may be the same |
| `db.py` | Database tables |
| `index.html`, `login.html`, `connect.html`, `logo.svg`, `icon.svg` | Pages, logo and browser tab icon |
| `static/` | The style, script, icons and fonts of the pages |
| `pictures/` | The pictures on this page |
| `test_main.py` | Tests |

Passwords are stored as salted scrypt hashes, and session tokens as SHA-256 hashes, so a stolen database cannot be used to log in directly. The session cookie is HttpOnly and SameSite=Strict.

## Run (Windows)

```
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload
```

Open http://127.0.0.1:8000. The first account you create is the supervisor.

To use AI for reading reports, set a [Claude API](https://platform.claude.com) key before starting the server. Never put the key in a file you upload.

```
set ANTHROPIC_API_KEY=your-key
```

## Sensors and Thiqa

Machines do not send their readings to Sanad. They send them to [Thiqa](https://github.com/Ali-Alsuhaibani/thiqa), a separate app that watches every machine. It reports two kinds of problems to Sanad:

- A reading stayed over its limit for three readings in a row.
- A sensor cannot be trusted, or the machine is running in an unusual way.

Thiqa sends them to `POST /thiqa-reports` with the key from `sensor_key.txt` in the `X-Sensor-Key` header. Sanad makes that file when it first starts. Do not share it.

People log in to Thiqa with their Sanad account, and each app has a button that opens the other. If Thiqa is not at `http://127.0.0.1:8001`, set its address in `THIQA_URL`.

## Use it from Claude Desktop (MCP)

Claude can report faults, list them and update repairs. The web app must be running.

Each person uses their own account. The first time Claude needs access, a page opens in the browser. The person logs in, checks the code and presses Allow. Claude never sees the password and gets the same role as that person. The connection lasts up to 8 hours, or until they ask Claude to disconnect or close Claude Desktop.

In Claude Desktop, open Settings > Developer > Edit Config and add this, with your own path:

```json
{
  "mcpServers": {
    "maintenance": {
      "command": "C:\\path\\to\\maintenance\\.venv\\Scripts\\python.exe",
      "args": ["C:\\path\\to\\maintenance\\mcp_server.py"]
    }
  }
}
```

Then quit Claude Desktop completely and open it again.

## Tests

```
pytest -v
```

The tests cover the fault rules, reports from Thiqa, machine states, duplicate reports, login, role permissions, corrections, history, account changes, the keyword rules, the MCP tools and the fallback when the AI call fails. They use a temporary database and never call the real AI.

## Limitations

- This is a prototype. It has not been used in a real factory.
- A machine is recognised by its name and location, so the same machine written in Arabic and in English appears twice.
- Without Thiqa, only people can report faults.
- Thiqa cannot tell if someone is hurt, so its reports show injuries as not known until a person adds to them.
- Speech works in Chrome and Edge, and the browser may send the audio to its own speech service.
- With an API key set, or through Claude Desktop, the report text is sent to Anthropic. A site with confidential data would need a local model.
- The dashboard finds duplicates by machine name and location, so it misses the same machine written in Arabic and in English. Claude is told to check for this.
- Anyone who knows a username can lock it by trying wrong passwords. A supervisor can unlock a team member by setting a new password.
- There is no HTTPS, so it should only run on your own computer.

## Credits

The font is [IBM Plex Sans](https://github.com/IBM/plex) (SIL Open Font License), and most icons are from [Lucide](https://lucide.dev) (ISC License). Both licenses are in the `static` folder.
