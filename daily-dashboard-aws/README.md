# Daily Dashboard on AWS

A private web dashboard, refreshed by Claude every morning at 7:15 AM IST, with five panels:

| Panel | What it shows | Where the data comes from | Details
|---|---|---|
| **Gmail** | Headline, counts, important mail with tags (due, work, bill, possible phishing), action-item checkboxes, breakdown, what to skip | Your Gmail over IMAP (read-only) → Claude |
| **My stocks** | Value, invested, total P/L, today's change, and a table of holdings with 30-day lines and portfolio weight | The spreadsheet you upload + Yahoo Finance prices (no Claude) |
| **Buy / sell signals** | TRIM / ADD / REVIEW / HOLD per stock with a reason and confidence | Your holdings and prices + your max-position rule → Claude |
| **BDA site auctions** | New auction banner (registration and bidding dates, EMD) and a table of layouts, sites, sizes and reserve prices | BDA web pages → Claude |
| **Jobs** | Jobs from your LinkedIn alert emails, match % against your profile, filters (all, strong match, remote) | LinkedIn alert emails in Gmail → Claude |

On an iPhone (or any screen under 700px wide) the page switches to a phone layout: jump chips, three at-a-glance tiles, a stock list instead of the table, and "show more" on long lists. Every panel has its own refresh button, plus **Refresh all**.

## How it fits together

```
Browser ──> CloudFront ──> S3 (the page: frontend/)
               │
               └─ /api/* ──> API Gateway (Cognito token required) ──> Lambda API ──> S3 data bucket
                                                                        │
                                       Refresh buttons / upload ────────┘ (starts the job in the background)

EventBridge Scheduler (7:15 IST) ──> Lambda job ──> Gmail IMAP, Yahoo Finance, BDA pages, Claude API ──> S3 data bucket
                                         └── keys from Secrets Manager

GitHub push to main ──> GitHub Actions (tests, then OIDC sign-in to AWS) ──> AWS CDK deploy
```

| Folder | What's in it |
|---|---|
| `frontend/` | The dashboard (`index.html`, `app.js`, `auth.js` for Cognito sign-in with PKCE, `style.css` incl. the phone layout). No build step. |
| `backend/api/` | Lambda behind the API: summaries, holdings, spreadsheet upload (`holdings_import.py`), refresh. |
| `backend/job/` | Lambda that builds each panel: `mail_fetch.py`, `stocks.py`, `bda.py`, `claude.py` (all prompts), `handler.py`. |
| `backend/common/` | S3 JSON store (one file per panel) and Secrets Manager helper. |
| `infra/` | AWS CDK app (Python). `DailyDashboard` is the app; `DailyDashboardGithubOidc` is the one-time GitHub deploy role. |
| `tests/` | pytest tests (no AWS needed). |
| `.github/workflows/deploy.yml` | Tests every push and PR; deploys on push to `main`. |

The Lambdas use only Python's standard library and boto3 (already in the Lambda runtime), so there's nothing to bundle. That includes reading .xlsx files.

## What you need

- An AWS account, and the [AWS CLI v2](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) signed in (`aws configure sso`, or `aws configure`).
- Python 3.12, Node.js 20 or 22, Git, and VS Code.
- A Claude API key from [console.anthropic.com](https://console.anthropic.com).
- A Gmail app password: turn on 2-Step Verification, create one at https://myaccount.google.com/apppasswords, and make sure IMAP is enabled in Gmail settings.
- For the Jobs panel: in LinkedIn → Jobs → Job alerts, set your alerts to **email** the same Gmail address.

## 1. Open it in VS Code and run the tests

```bash
cd daily-dashboard-aws
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pytest -q
```

## 2. Set your options

Edit `infra/cdk.json` → `context`:

| Key | Meaning |
|---|---|
| `region` | AWS region, default `ap-south-1` (Mumbai). |
| `githubRepo` | `parik78-sudo/daily-dashboard-aws`. Change it if your repo has another name. |
| `jobProfile` | **Fill this in.** One or two sentences on the jobs you want: role, seniority, skills, cities, remote/hybrid, salary floor. Claude scores the alert jobs against it. |
| `maxPositionPct` | Your rule for signals: no single stock above this % of the portfolio (default 20). |
| `defaultSymbolSuffix` | Added to tickers in your spreadsheet that have no exchange suffix: `.NS` (NSE, default), `.BO` (BSE), or `""` for US tickers. |
| `bdaUrls` | Pages the BDA panel reads. |
| `alertEmail` / `budgetUsd` | Get an email when the month's AWS bill passes 80% of this amount. Leave the email empty to skip. |
| `claudeModel` | `claude-sonnet-5-5` (default) or `claude-haiku-5-5` (much cheaper). |
| `scheduleCron` / `scheduleTimezone` / `scheduleLabel` | When the daily refresh runs. |
| `refreshCooldownSeconds` | Minimum gap between manual refreshes of one panel (default 300). |
| `domainName` / `certificateArn` | Optional custom domain (see below). |

## 3. First deploy (from your laptop)

```bash
cd infra
npx aws-cdk@2 bootstrap            # once per account and region
npx aws-cdk@2 deploy DailyDashboard
```

Note the outputs: `SiteUrl`, `UserPoolId`, `AppSecretArn`, `JobFunctionName`, `DataBucketName`.

## 4. Add your keys

Create `secret.json` (it's in `.gitignore`; delete it afterwards):

```json
{
  "ANTHROPIC_API_KEY": "sk-ant-...",
  "GMAIL_ADDRESS": "you@gmail.com",
  "GMAIL_APP_PASSWORD": "abcd efgh ijkl mnop"
}
```

```bash
aws secretsmanager put-secret-value --secret-id <AppSecretArn> --secret-string file://secret.json
rm secret.json
```

## 5. Create your login

Nobody can sign up on their own. Create your user (the first name is used in the greeting):

```bash
aws cognito-idp admin-create-user \
  --user-pool-id <UserPoolId> \
  --username you@example.com \
  --user-attributes Name=email,Value=you@example.com Name=email_verified,Value=true Name=given_name,Value=Pari
```

Cognito emails you a temporary password. Open `SiteUrl`, sign in, and set your own password. You can turn on an authenticator-app code (MFA) afterwards.

Then upload your holdings spreadsheet and press **Refresh all**. On your iPhone, open `SiteUrl` in Safari and use Share → **Add to Home Screen** to get an app icon.

## Your holdings spreadsheet

Upload a `.xlsx` or `.csv` (up to 2 MB). The importer looks in the first 25 rows for a header row with:

- a **symbol** column: Symbol, Ticker, Instrument, Stock, Scrip or Trading symbol
- a **quantity** column: Qty, Quantity, Shares or Units
- optionally an **average cost** column: Avg cost, Average price, Buy average or Buy price

Typical broker holdings exports work as they are. Rows without a quantity (like a Total row) are skipped. NSE series suffixes like `-EQ` are removed, and the same stock on two rows is added up with a weighted average cost. Each upload replaces the previous list and fetches prices right away.

## 6. Deploy from GitHub

1. Create an empty repo `daily-dashboard-aws` on GitHub and push this folder:
   ```bash
   git init -b main && git add . && git commit -m "Daily dashboard"
   git remote add origin https://github.com/parik78-sudo/daily-dashboard-aws.git && git push -u origin main
   ```
2. Create the deploy role (once). Only your repo's `main` branch can use it:
   ```bash
   cd infra
   npx aws-cdk@2 deploy DailyDashboardGithubOidc -c githubRepo=parik78-sudo/daily-dashboard-aws
   ```
   If your account already has a GitHub OIDC provider, add `-c existingOidcProviderArn=arn:aws:iam::<account>:oidc-provider/token.actions.githubusercontent.com`.
3. In GitHub: **Settings → Environments → New environment** `production` (you can require your approval there), then **Settings → Secrets and variables → Actions → Variables**:
   - `AWS_DEPLOY_ROLE_ARN` = the `DeployRoleArn` output
   - `AWS_REGION` = e.g. `ap-south-1`

From now on, every pull request runs the tests and a CDK synth, and every push to `main` deploys.

## Everyday commands

```bash
# Run panels now from the terminal (skips the button cooldown)
aws lambda invoke --function-name <JobFunctionName> --cli-binary-format raw-in-base64-out \
  --payload '{"panels":["bda","jobs"]}' out.json && cat out.json

# Watch the job's logs
aws logs tail /aws/lambda/<JobFunctionName> --follow

# See what a panel saved
aws s3 cp s3://<DataBucketName>/panels/signals.json -
```

## Custom domain (optional)

1. In **ACM, region us-east-1**, request a certificate for e.g. `dash.example.com` and validate it.
2. Set `domainName` and `certificateArn` in `infra/cdk.json` and deploy.
3. Point a DNS CNAME (or a Route 53 alias) for `dash.example.com` at the CloudFront domain shown in the console.

## Costs (personal use)

AWS stays around $1–2 a month: Cognito, Lambda and S3 are inside the free tiers at this size, plus $0.40 for the secret and a domain if you add one. Claude makes four calls per full refresh (Gmail, signals, BDA, jobs), roughly 90k tokens in and 8k out: about **$8 a month on Sonnet 5.5** or **under $0.50 on Haiku 5.5** for one daily run. Refreshing the stocks panel alone costs nothing. Each manual **Refresh all** costs about the same as one daily run.

## Good to know

- Gmail is opened **read-only**; nothing is marked read, moved or deleted. Email text is sent to the Claude API to be summarised.
- **Signals are information, not financial advice.** They come only from your numbers and your position rule; Claude is told not to invent news.
- Stock prices come from Yahoo Finance's public chart endpoint, which is unofficial and can change or rate-limit. To use a provider with an API key, replace `fetch_chart()` in `backend/job/stocks.py`.
- The BDA panel reads the pages in `bdaUrls`. If a site blocks the request or only shows its content after JavaScript runs, the panel says it couldn't open that page; point `bdaUrls` at pages that work.
- Job links only go to LinkedIn job IDs that actually appear in your alert emails.
- The data bucket keeps 30 days of old versions, so you can restore `holdings.json` if needed.
- `npx aws-cdk@2 destroy DailyDashboard` removes the stack. The data bucket and user pool are kept on purpose; delete them in the console if you want them gone.
