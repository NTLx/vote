# Vote Together

[简体中文](README.md) · [Project website and user guide](https://ntlx.github.io/vote/) · [Project requirements (Chinese)](项目需求与约束.md)

Vote Together is a self-hosted tool for polls, bill splitting, and match scoring. Guests can see poll results, split bills using public voter lists, and keep score with a full-screen scoreboard. Sign in to create single-choice or multiple-choice polls and vote in open polls. The app supports Simplified Chinese and English and follows the system color scheme. The home page groups polls by activity week, putting the current week first and past weeks in a collapsed archive. While a poll is open, its creator or an administrator can delete an option after reviewing the affected vote count and confirming; only that option's current votes are removed, at least one option remains, and the deletion is recorded in public history. History starts when the feature is deployed; earlier activity is not backfilled. Deleting a poll permanently removes all of its history.

## PWA installation and offline use

1. Open your self-hosted app. Use the browser’s install option when available. PWA features need HTTPS. HTTP on localhost works for local testing.
2. While online, open **Scoreboard** in the browser or installed app you plan to use. Wait for **Offline resources ready** below the swipe tip in the toolbar. You can then open or reload the scoreboard offline.
3. If you launch the installed app offline, open **Scoreboard** from the offline notice. Scoring, the whistle, full screen, game point, and score reset all work offline. Each new page starts at zero.

Polls, accounts, voter lists for bill splitting, and management require the server. The offline cache stores the app shell and static assets. Submit forms while connected. Opening the scoreboard online restores missing resources. If preparation fails, reconnect and reopen the scoreboard. When it says **Offline update downloaded**, close all tabs and installed app windows for that site, then reopen it.

## Return to the home page

Select **Vote Together** next to the check mark in the upper-left corner of any app page, including poll details, account pages, management, Bill splitter, and Scoreboard. The home page opens the first poll in the activity-week grouping: this week, future weeks, unassigned polls, then the collapsed archive. If the scoreboard is in full screen, select **Exit full screen** first, then select **Vote Together**.

## One-click Vercel deployment

[![Deploy with Vercel](https://vercel.com/button)](https://vercel.com/new/clone?repository-url=https%3A%2F%2Fgithub.com%2FNTLx%2Fvote&env=ADMIN_USERNAME%2CADMIN_PASSWORD%2CSECRET_KEY&stores=%5B%7B%22type%22%3A%22integration%22%2C%22integrationSlug%22%3A%22tursocloud%22%2C%22productSlug%22%3A%22database%22%2C%22protocol%22%3A%22storage%22%7D%5D&envLink=https%3A%2F%2Fgithub.com%2FNTLx%2Fvote%23vercel-%E4%B8%80%E9%94%AE%E9%83%A8%E7%BD%B2)

No dedicated server is required. Vercel runs the Flask application and serves static assets through its CDN; Turso (libSQL) persists application data.

1. Click the button to import the repository into your GitHub and Vercel accounts. Connect or create a Turso database using the Marketplace integration.
2. Configure the following environment variables. The Turso integration supplies the database connection variables; confirm they are present before deployment.
3. Deploy, open the provided HTTPS URL, check `/healthz`, then register an account, create a poll, and install the PWA.

| Environment variable | Purpose |
| --- | --- |
| `ADMIN_USERNAME` | Administrator login name |
| `ADMIN_PASSWORD` | Strong independent random administrator password |
| `SECRET_KEY` | Separate persistent random session key (e.g. `openssl rand -hex 32`) |
| `TURSO_DATABASE_URL` | Turso database URL (`libsql://` or HTTPS) |
| `TURSO_AUTH_TOKEN` | Read/write database credential |
| `VOTE_PUBLIC_ORIGIN` (optional) | Canonical HTTPS origin for shared links |

If Turso is already installed, you can also import the repository in Vercel, use its Flask framework preset and repository root, connect your database, and configure the variables above. Never commit credentials. Vercel does not use a persistent local database file; missing database configuration prevents startup. The application initializes its schema automatically and retains data on upgrades. Use separate databases and secrets for Preview and Production. Keep the production database and session key unchanged on redeployment.

Docker and Vercel are two deployment options for the same application. They use independent databases by default; data migration and synchronization are not automatic. Usage limits and costs depend on the selected Vercel and Turso plans.

### Administrator login and credential changes

Choose your own `ADMIN_USERNAME` and `ADMIN_PASSWORD` at deployment time. There is no default password and no administrator registration step. Open the site's login page or management entry and sign in using these two values.

To reset or change credentials, open **Settings → Environment Variables** in the Vercel project, update `ADMIN_USERNAME` or `ADMIN_PASSWORD` for the intended environment (Production or Preview), and redeploy it. No Turso database changes are needed; regular users and polls are preserved. Keep `SECRET_KEY` unchanged for normal upgrades. If credentials are compromised, rotate `SECRET_KEY` as well to invalidate existing sessions on the new deployment, including regular user sessions. Changing only the administrator password does not immediately revoke previously issued administrator sessions, which last up to eight hours. Older deployments can retain their original environment variables; review their access permissions separately.

## Deploy with Docker Compose

For a first-time deployment on a Linux host, clone the repository and create a local `compose.yaml` and `.env` from the examples. Set `ADMIN_PASSWORD` and `SECRET_KEY` in `.env` to separate random values. Set `VOTE_UID` and `VOTE_GID` to the host user and group that own `./data`. Both default to 1000.

```sh
git clone https://github.com/NTLx/vote.git
cd vote
install -d -m 700 data
install -m 600 compose.example.yaml compose.yaml
install -m 600 .env.example .env
```

```sh
docker compose up -d --build --wait
```

On the Docker host, open `http://localhost:56789/`, or use the server's address and port `56789` from another device. By default, the app serves HTTP on all IPv4 interfaces. Access from other devices depends on your host and network rules. Set `VOTE_BIND` to choose a listening address. Put the app behind an HTTPS reverse proxy to install it from other devices.

To update an existing deployment, update the source and rerun `docker compose up -d --build --wait`. Check that the container is healthy with `docker compose ps`, run `curl -fsS http://127.0.0.1:56789/healthz`, and verify the affected pages.

The home page and direct poll pages provide Open Graph previews with a title, description, and thumbnail. When sharing a site behind an HTTPS reverse proxy, add `VOTE_PUBLIC_ORIGIN: ${VOTE_PUBLIC_ORIGIN:-}` to the Compose service's `environment` if needed, then set `VOTE_PUBLIC_ORIGIN` in `.env` to the public origin, such as `https://vote.example.com`. The site and its thumbnail should both be reachable by guests. Use the `/polls/<id>` link to share a specific poll.

Compose reads the administrator credentials from `ADMIN_USERNAME` and `ADMIN_PASSWORD`. Rebuilding the container preserves the SQLite database at `./data/vote.sqlite3`. Poll history is stored in this same database; startup creates the history table when upgrading an existing deployment without replacing its accounts, polls, or votes. History begins accumulating after this version is deployed and does not backfill earlier activity. Keep the same `SECRET_KEY` to preserve current browser sessions. Changing it invalidates those sessions.

The local `compose.yaml`, `.env`, and data directory stay outside Git and the Docker build context. If an older checkout still tracks `compose.yaml`, back up your local configuration before pulling the update and restore it afterward.

Gunicorn uses `/tmp/vote-gunicorn.ctl` as its control socket inside the container. Use this command to see its workers.

```sh
docker compose exec vote gunicornc -s /tmp/vote-gunicorn.ctl -c 'show workers'
```

## Use a prebuilt image

Pushes to `main` update `ghcr.io/ntlx/vote:latest`. A Git tag in the form `vX.Y.Z` builds an image with the same tag, such as `ghcr.io/ntlx/vote:v2.0.0`. Both image tags support Linux `amd64` and `arm64`. The `org.opencontainers.image.revision` label identifies the source commit, and `org.opencontainers.image.version` identifies the image version.

Prepare `./data`, `.env`, and your local `compose.yaml` as described above. In the `vote` service, replace `build: .` with `image: ghcr.io/ntlx/vote:v2.0.0` to pin a release, or use `image: ghcr.io/ntlx/vote:latest` to follow the main branch. To upgrade a pinned deployment, change the image tag before running these commands.

```sh
docker compose pull vote
docker compose up -d --wait
```

After startup, check the container and `/healthz` as described above. Use `docker buildx imagetools inspect ghcr.io/ntlx/vote:latest` to check which architectures the image supports.

See the [release policy](项目需求与约束.md#71-正式发布与版本号) for version numbering. The PWA uses the build ID to update offline resources. The release image and `latest` share that ID when built from the same commit. Deploying a new commit downloads a new set of offline resources.

## Polls and accounts

- All polls, the management list, and the Bill splitter share the same ordering. Open polls appear first, with the most recently active on top. Open polls without recorded activity follow those with activity. When activity times match or are absent for both polls, higher poll IDs come first. Closed and expired polls appear afterward, also by descending poll ID. The home page opens the first poll in that order.
- After signing in, select **I created** or **I voted in** under **All polls** to narrow the list. Select the same button again to clear it. **I voted in** shows polls where you still have a vote.
- Creating a poll, voting, changing a vote, withdrawing a vote, or reopening a poll updates its activity time. Changing the language in the header preserves the current form values.
- Registration requires a nickname and password. Nicknames are unique across the site. Registration, renaming, and administrator nickname setup ignore case and full-width differences when checking for duplicates. If you clear your cookies or change devices, sign in again to edit your votes in open polls. User passwords are stored as hashes.
- Upgrades preserve nicknames and votes from before password-based sign-in. Existing nickname-only users can select **Set password** in the original browser while its cookie is still present. After setting a password, they can sign in on another device. A public nickname alone cannot recover an old voting identity if the cookie is gone.
- Each option shows voter nicknames in the order votes were cast. The highest vote count sets the full length of the results bars. When updating a multiple-choice vote, choices you keep retain their position. New or reselected choices put your nickname at the end of their lists. Deselecting an option removes your nickname from that option only.
- After signing in, select **Create poll** from the home page or **Manage polls**. Choose single or multiple choice, enter a title and 1–20 distinct options, and add a description or deadline if needed. Administrators can create polls directly and can vote after setting a public nickname.
- While a poll is open, its creator or an administrator can change its title, description, and option names, add options, or delete an option. Deletion requires confirmation after showing the affected vote count; it removes only that option's votes and leaves at least one option. Renamed options keep their votes and voter order.
- The creator or an administrator can independently set each existing option to **Court booked**, **Cancelled**, or a custom status of up to 10 Chinese characters or approximately 20 English characters. Non-empty statuses appear as badges beside their options. They do not affect vote counts or ballots and remain editable after the poll closes.
- **View change history** is available to all visitors on each poll detail page. It records creation, title/description/option edits and deletions, activity-week and option-status changes, deadline changes, opening/closing, and each member's option-level votes, changes, and withdrawals. Each entry shows the actor, a description, and a Beijing-time timestamp; multiple changes in one submission are grouped together. Activity from before deployment is not backfilled.
- Polls stay open through the selected date in Beijing time. Results stay visible after closing, and voting and detail edits stop. To reopen an expired poll, extend or clear its deadline. If someone closed it manually, a creator or administrator must also reopen it.

## Activity weeks and past sign-ups

When creating or editing a poll, optionally set its **Activity week** by choosing any date in that week. The app normalizes it to Monday and groups the week Monday through Sunday. Leave it blank to keep the poll ungrouped. The home page shows this week first, upcoming weeks next, unassigned polls after them, and past weeks in a collapsed **Past sign-ups** archive. Archiving does not close or delete a poll, its votes, or its history. Existing polls are not backfilled and remain ungrouped until edited. You can still change the activity week after a poll closes.

## Management

Sign in from the home page or the gear icon. Both entry points share the same session. The header icons open GitHub, Help, the language switcher, and Management. Use **My profile** and **Manage polls** to switch panels. Administrators also have **Manage users**. Edit your nickname and password or sign out in **My profile**. Administrator passwords are set in the deployment configuration. **Create poll** is in **Manage polls**. Regular users manage their own polls, and administrators manage all polls.

In **Manage users**, administrators can see account status, registration and last sign-in times, the latest recorded vote, and counts of polls created and voted in. Select a nonzero count to open the matching polls. Administrators can also reset passwords here.

Next to **Create poll**, **I created** and **I voted in** work with the filters and sort order already applied. You can also select a shortcut first, set a keyword, participant nickname, creation date, or deadline, and select **Apply filters and sorting**. Administrators can also filter by creator. Select **Clear filters and sorting** to reset the shortcut and the other filters.

Regular users see their own polls by default. Under **I voted in**, they can also open polls created by others where they still have a vote. Date ranges include both endpoints and use Beijing time. Sort by recent activity, creation time, or deadline. Administrators can also sort by creator. Missing times on older accounts or polls appear as **Not recorded**.

Select multiple polls to open, close, or delete them together. Use **Change deadline** before reopening an expired poll. Deletion requires confirmation and removes the selected polls along with their options, votes, and all associated change-history entries.

After changing your nickname, use the new one to sign in. Your existing votes stay in place and display the new nickname. Changing your password requires signing in again on other devices. An administrator reset generates a random password and invalidates the user's former password and existing sessions.

## Bill splitter

Open **Bill splitter** on the app home page. Guests can use it. Choose the entire poll to count each voter once, or choose one option to split the bill among its voters. The amount, weights, and results stay on the current page.

Enter a non-negative whole-number total. The default weight is 1. You can change it for everyone or set individual weights. Weights are non-negative and allow up to two decimal places. At least one person must have a positive weight. Each share is proportional to its weight and rounds up to a whole number, so the sum may exceed the original total. **Copy results** gives one nickname and amount per line.

## Match scoreboard

Open **Scoreboard** next to **Bill splitter** on the home page, or open `/scoreboard` on your deployment. Guests can use it directly.

- **Read scores from across the court** — The cards use the available screen space. The sides sit next to each other in wide layouts and stack in tall, narrow layouts. Digits scale proportionally and stay centered with room around their edges.
- **Keep play moving** — Both sides start at `00:00` and can score from `00` to `99`. Each side's `+` and `−` sit directly below the tens and ones cards. Swipe up on a score to add a point or down to subtract one. The digits flip in the same direction. Switch quickly between the whistle, score buttons, and swipes. Button feedback keeps the touch targets in place. With reduced motion enabled, scores update directly.
- **Toolbar tips** — The swipe tip and offline status each occupy one line between **Blow whistle** and **Reset scores**. Longer text scrolls in place. With reduced motion enabled, you can scroll it horizontally yourself.
- **Whistle** — Select **Blow whistle** next to the title in the upper left. The button widens on larger screens for easier tapping. Its color shows when the whistle has sounded, and screen readers can read the state. A successful point addition resets the color. Subtracting a point or trying to add past `99` preserves it.
- **Game point and lead** — Choose a single preset under **Game point** from `10`, `14`, `20`, and `24`, or select **Custom** and enter a two-digit number from `10` to `99`. Scores at or above that number turn bright yellow. Select **None** to clear the yellow highlight. Both sides use the same background at a tie. When a side leads, only that side's cards brighten. Both indicators are readable in light and dark modes.
- **Reset scores** — Select **Reset scores** to the left of **Game point** to open a confirmation dialog that blurs the background. Select **Confirm reset** to return both scores to zero and reset the whistle to **Not blown**. The game-point setting stays in place. Select **Cancel** to continue the match.
- **Full screen** — Select **Full screen** to enlarge the scores while keeping scoring, the whistle, and game-point settings available. If native full screen is unavailable, the scoreboard fills the browser's viewport. Changing the display mode or language preserves the match state for the current page. Reloading starts over.
