# Polymarket Crypto Binomial & Friction Edge Scanner (MCP Ready)

> **Quick Start ($0 to try):** Zero wallet or API keys required. Apify Free Plan gives **$5/month free credit** (500 market scans at $0.01/market). Click **Start** now (default 10 markets = $0.10 credit), or try the interactive simulator at https://eu-compliance-suite-api-w9d7.vercel.app/polyquant.

Read-only quantitative pricing & friction stress-test Actor for active **Polymarket** crypto markets (`BTC`, `ETH`, `SOL`, `XRP`).

- **Zero real orders / zero wallets / zero private keys** — public APIs only.
- Automatic multi-exchange failover (**Binance -> Kraken -> Coinbase**) for spot prices and 1-minute realized volatility.
- Proper payoff modeling: **CRR-50 Binomial Tree** for European expiry contracts (`above`, `below`, `up or down`) and **One-Touch Reflection Principle** for path-dependent barrier contracts (`reach`, `hit`, `dip to`).
- Deducts **spread / 2 + taker fee + slippage + execution latency adverse-selection penalty** and calculates conservative **1/4 Kelly** virtual sizing.
- Suggested Pay-Per-Event pricing: **`$0.01 / market analyzed`** (`market-analyzed` event).

> **Disclaimer**: Pure research, educational, and paper-trading analytics. Not financial or investment advice.
