# Vote Together

[简体中文](README.md) · [Project website and user guide](https://ntlx.github.io/vote/) · [Project requirements (Chinese)](项目需求与约束.md)

Vote Together is a self-hosted tool for polls, bill splitting, and match scoring. Guests can see poll results, split bills using public voter lists, and keep score with a full-screen scoreboard. Sign in to create single-choice or multiple-choice polls and vote in open polls. The app supports Simplified Chinese and English and follows the system color scheme.


## PWA installation and offline use

Vote can be installed as a standalone app from a supported browser. On the first online visit, it caches the shared app shell, first-party CSS and JavaScript, fonts, icons, and scoreboard resources. Once “Offline resources ready” appears under the swipe tip in the scoreboard toolbar, the scoreboard can be launched and used without a network connection, including scoring, animations, full screen, game points, and the whistle sound.

Polls, users, sign-in, permissions, bill-splitting lists, and management actions always require the server. Business data is never cached, and offline form submissions are not queued. Other pages show an offline notice when the server cannot be reached.

PWA installation and Service Workers require HTTPS, except for localhost development. Plain HTTP on a LAN IP address does not provide reliable PWA installation or offline support. Opening the scoreboard online restores missing offline resources. If the scoreboard says “Offline update downloaded”, close all Vote pages and reopen the app to apply the update.

## Return to the home page

Select **Vote Together** next to the check mark in the upper-left corner of any app page, including poll details, account pages, management, Bill splitter, and Scoreboard. The home page opens the first poll in the default order. If the scoreboard is in full screen, select **Exit full screen** first, then select **Vote Together**.

## Deploy with Docker Compose

For a first-time deployment, create a local `compose.yaml` and `.env` from the examples. Set `ADMIN_PASSWORD` and `SECRET_KEY` in `.env` to separate random values. If your deployment user has a different UID or GID from 1000, set `VOTE_UID` and `VOTE_GID` to that user's IDs.

```sh
install -d -m 700 data
install -m 600 compose.example.yaml compose.yaml
install -m 600 .env.example .env
```

```sh
docker compose up -d --build --wait
```

Open `http://localhost:56789/`, or use the server's address and port `56789` from another device. By default, the app serves HTTP on all IPv4 interfaces. Access from other devices depends on your host and network rules. Set `VOTE_BIND` to choose a listening address.

To update an existing deployment, update the source and rerun `docker compose up -d --build --wait`. Check that the container is healthy with `docker compose ps`, run `curl -fsS http://127.0.0.1:56789/healthz`, and verify the affected pages.

The home page and direct poll pages provide Open Graph previews with a title, description, and thumbnail. When sharing a site behind an HTTPS reverse proxy, add `VOTE_PUBLIC_ORIGIN: ${VOTE_PUBLIC_ORIGIN:-}` to the Compose service's `environment` if needed, then set `VOTE_PUBLIC_ORIGIN` in `.env` to the public origin, such as `https://vote.example.com`. The site and its thumbnail should both be reachable by guests. Use the `/polls/<id>` link to share a specific poll.

Users and administrators share the same sign-in session across the home page and the management page. The header icons open GitHub, Help, the language switcher, and Management. Compose reads the administrator credentials from `ADMIN_USERNAME` and `ADMIN_PASSWORD`. Rebuilding the container preserves the SQLite database at `./data/vote.sqlite3`. Keep the same `SECRET_KEY` to preserve current browser sessions. Changing it invalidates those sessions.

The local `compose.yaml`, `.env`, and data directory stay outside Git and the Docker build context. If an older checkout still tracks `compose.yaml`, back up your local configuration before pulling the update and restore it afterward.

Gunicorn uses `/tmp/vote-gunicorn.ctl` as its control socket inside the container. Use this command to see its workers.

```sh
docker compose exec vote gunicornc -s /tmp/vote-gunicorn.ctl -c 'show workers'
```

## Polls and voting

- All polls, the management list, and the Bill splitter share the same ordering. Open polls appear first, with the most recently active on top. When activity times match or are missing, newer polls appear first. Closed and expired polls appear afterward, newest first. The home page opens the first poll in that order.
- After signing in, select **I created** or **I voted in** under **All polls** to narrow the list. Select the same button again to clear it. **I voted in** shows polls where you still have a vote.
- Creating a poll, voting, changing a vote, withdrawing a vote, or reopening a poll updates its activity time. Changing the language in the header preserves the current form values.
- Registration requires a nickname and password. Nicknames are unique across the site. Registration, renaming, and administrator nickname setup ignore case and full-width differences when checking for duplicates. If you clear your cookies or change devices, sign in again to edit your votes in open polls. User passwords are stored as hashes.
- Upgrades preserve nicknames and votes from before password-based sign-in. Existing nickname-only users can select **Set password** in the original browser while its cookie is still present. After setting a password, they can sign in on another device. A public nickname alone cannot recover an old voting identity if the cookie is gone.
- Each option shows voter nicknames in the order votes were cast. When updating a multiple-choice vote, choices you keep retain their position. New or reselected choices put your nickname at the end of their lists. Deselecting an option removes your nickname from that option only.

## Management

Select the gear icon in the header. Use **My profile** and **Manage polls** to switch panels. Administrators also have **Manage users**. Edit your nickname and password or sign out in **My profile**. Administrator passwords are set in the deployment configuration. **Create poll** is in **Manage polls**. Regular users manage their own polls, and administrators manage all polls.

In **Manage users**, administrators can see account status, registration and last sign-in times, the latest recorded vote, and counts of polls created and voted in. Select a nonzero count to open the matching polls. Administrators can also reset passwords here.

Next to **Create poll**, **I created** and **I voted in** work with the filters and sort order already applied. You can also select a shortcut first, set a keyword, participant nickname, creation date, or deadline, and select **Apply filters and sorting**. Administrators can also filter by creator. Select **Clear filters and sorting** to reset the shortcut and the other filters.

Regular users see their own polls by default. Under **I voted in**, they can also open polls created by others where they still have a vote. Date ranges include both endpoints and use Beijing time. Sort by recent activity, creation time, or deadline. Administrators can also sort by creator. Missing times on older accounts or polls appear as **Not recorded**.

Select multiple polls to open, close, or delete them together. Use **Change deadline** before reopening an expired poll. Deletion requires confirmation and removes the selected polls along with their options and votes.

After changing your nickname, use the new one to sign in. Your existing votes stay in place and display the new nickname. Changing your password requires signing in again on other devices. An administrator reset generates a random password and invalidates the user's former password and existing sessions.

## Container images

Pushes to `main` trigger a GitHub Actions build for Linux `amd64` (x86-64) and `arm64` (AArch64) and update `ghcr.io/ntlx/vote:latest`. Docker selects the image for your host architecture. The `org.opencontainers.image.revision` label records the Git commit used for the build.

```sh
docker pull ghcr.io/ntlx/vote:latest
```

Use `docker buildx imagetools inspect ghcr.io/ntlx/vote:latest` to check which architectures the image supports.

## Create polls and split bills

Signed-in users and administrators can create polls. Administrators set a separate public nickname before they can vote. Poll creators and administrators can edit the title, description, and option names, and add options. Renaming an option preserves its ID, votes, and voter order. Administrators can edit polls from the poll page or the management list, including polls created before an upgrade.

A poll with a deadline stays open through the selected date in Beijing time. After the deadline, voting and editing stop. Use **Change deadline** to extend or clear the deadline. If someone closed the poll manually, the creator or an administrator also needs to reopen it. Guests can view open and closed poll results.

Guests can use the **Bill splitter**. The amount, weights, and results stay on the current page. Choose the entire poll to count each voter once, even in a multiple-choice poll, or choose one option to split the bill among its voters.

Enter a non-negative whole-number total. The default weight is 1. You can change the default weight and override it for individual voters, using up to two decimal places. Each share is proportional to its weight and rounds up to the next whole number when needed. Choose **Copy results** to copy one nickname and amount per line.

## Match scoreboard

Open **Scoreboard** next to **Bill splitter** on the home page, or open `/scoreboard` on your deployment. Guests can use it directly.

- **Read scores from across the court** — The cards use the available screen space. The sides sit next to each other in wide layouts and stack in tall, narrow layouts. Digits scale proportionally and stay centered with room around their edges.
- **Keep play moving** — Both sides start at `00:00` and can score from `00` to `99`. Each side's `+` and `−` sit directly below the tens and ones cards. Swipe up on a score to add a point or down to subtract one. The digits flip in the same direction. Switch quickly between the whistle, score buttons, and swipes. Button feedback keeps the touch targets in place. With reduced motion enabled, scores update directly.
- **Whistle** — Select **Blow whistle** next to the title in the upper left. The button widens on larger screens for easier tapping. Its color shows when the whistle has sounded, and screen readers can read the state. A successful point addition resets the color. Subtracting a point or trying to add past `99` preserves it.
- **Game point and lead** — Choose a single preset under **Game point** from `10`, `14`, `20`, and `24`, or select **Custom** and enter a two-digit number from `10` to `99`. Scores at or above that number turn bright yellow. Select **None** to clear the yellow highlight. Both sides use the same background at a tie. When a side leads, only that side's cards brighten. Both indicators are readable in light and dark modes.
- **Reset scores** — Select **Reset scores** to the left of **Game point** to open a confirmation dialog that blurs the background. Select **Confirm reset** to return both scores to zero and reset the whistle to **Not blown**. The game-point setting stays in place. Select **Cancel** to continue the match.
- **Full screen** — Select **Full screen** to enlarge the scores while keeping scoring, the whistle, and game-point settings available. If native full screen is unavailable, the scoreboard fills the browser's viewport. Changing the display mode or language preserves the match state for the current page. Reloading starts over.
