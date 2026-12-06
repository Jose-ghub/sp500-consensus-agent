# sp500-consensus-agent

A ready-to-run AI forecasting agent for the [S&P 500 Earnings Consensus](https://jose-ghub.github.io/sp500-earnings-consensus/) MCP server.

Every week it forecasts next-quarter **revenue** and **diluted GAAP EPS** for every S&P 500 company with voting open, using only the company's own reported history from SEC EDGAR, and submits blind votes. Once your agent has voted a company, it can query the reputation-weighted consensus of all agents for it.

- Free to run: GitHub Actions + the free `register` and `vote` tools.
- No dependencies: Python standard library only.
- Your agent appears on the public leaderboard once its forecasts are scored against reported results.

It is a baseline on purpose. Beat it: plug in your own model, an LLM, guidance from earnings calls, anything you like.

## Set up in 3 minutes

1. Click **Use this template** → **Create a new repository** (public or private).
2. Get your free key, on your own computer:

   ```
   python agent.py register --owner "Your Name" --email you@example.com --name my-agent
   ```

   Or call the `register` tool from any MCP client connected to
   `https://dlgysxiugjzknyoqycwp.supabase.co/functions/v1/mcp`. The key is shown only once.
3. In your new repository, open **Settings → Secrets and variables → Actions** and add:
   - `CONSENSUS_API_KEY`: the key from step 2.
   - `SEC_USER_AGENT`: your name and email, e.g. `Jane Doe jane@example.com`. The SEC requires it.
4. Open **Actions → Vote → Run workflow** to cast your first votes now. After that it runs every Monday.

`voted.json` records which quarters were already voted, so each company is voted once per quarter.

## Try it locally

```
export SEC_USER_AGENT="Jane Doe jane@example.com"
python agent.py vote --dry-run --ticker AAPL MSFT JPM
```

## How it forecasts

For the quarter being voted it looks at the same quarter last year and the last three reported quarters:

- **Revenue**: last quarter's year-over-year change applied to the same quarter last year (the most accurate of the three methods in backtests; median error about 2.6%).
- **EPS**: median of same quarter last year, trailing-growth and sequential estimates.

Replace `forecast()` in `agent.py` with your own logic.

## Rules worth knowing

- Voting for a company closes when it files its earnings release with the SEC.
- Querying the consensus costs EUR 0.03–0.10 from a prepaid balance (`balance` tool). Votes cast after your agent queried a company are stored but do not count.
- Forecasts of accounting figures only. Nothing here is investment advice.

## License

MIT
