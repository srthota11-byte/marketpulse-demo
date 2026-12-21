# Security, privacy, and licensing

## Local security model

MarketPulse serves the React application and API on `127.0.0.1`. It accepts the `localhost` and `127.0.0.1` Host headers, disables forwarded-header trust, and sends no cross-origin access grants. Same-origin mutations also require the terminal request header. The application uses this boundary for a single operator on a trusted machine. Processes and users with sufficient access to that machine can use the local API or database. The service has no account authentication or multi-user isolation.

FastAPI validates request types, identifier formats, dates, and pagination. List pages permit up to 100 rows and historical chart requests up to 2,000 bars. User-supplied SQL values are bound as parameters. Query fragments and static roots come from application code, with assets served from the build directory. The API does not accept filesystem paths. SQLite failures return a generic message. The browser receives an API cache restriction, a Content Security Policy, MIME sniffing protection, and a no-referrer policy.

Acquisition commands are explicit. Alpaca uses fixed HTTPS endpoints and blocks redirects. Massive validates pagination origin and path and blocks redirects. SEC collection uses fixed endpoints and identifies the operator with a declared User-Agent. Provider diagnostics record status and timing without returning credentials or the SEC operator contact. The credential-free demo needs no provider configuration or operator details and uses its own SQLite database. Keep provider credentials, private manifests, real-data SQLite files, SQLite sidecars, local reports, and screenshots made with an authenticated database inside ignored local storage. The managed export workflow permits project-generated synthetic data.

Disclosure titles and evidence are rendered as text. The application does not embed filing HTML or article bodies. External evidence links require HTTPS and reject embedded URL credentials. Source pages open with opener and referrer protections. Real filing metadata remains contextual evidence tied to a cited source.

## Release verification

The verification workflow checks locked Python installations, code quality, tests, package archives, the frontend build, and the synthetic demo. It audits locked dependencies and scans the allowlisted source snapshot and reviewed browser archive with redacted output. The hosted matrix covers Python 3.12 and 3.13 on Linux and macOS. A clean full dependency audit is required for a stable release. Pages deploys only after the browser checks and publication scans pass for the exact commit and the static archive passes checksum verification. [Verification workflow](../.github/workflows/verify.yml) · [Supply-chain review](phase-11-supply-chain.md)

## Third-party software and assets

| Material | License and distribution notes |
| --- | --- |
| FastAPI, Pydantic, Plotly | MIT |
| Uvicorn, Starlette, pandas | BSD-3-Clause |
| Exchange Calendars, Streamlit, tzdata, PyArrow | Apache-2.0 |
| Optional ranking | LightGBM 4.7.0 (MIT), SciPy (BSD-style plus wheel-specific notices), and macOS LLVM OpenMP (Apache-2.0 with LLVM exception). Source artifacts contain no wheels, shared libraries or model checkpoints. |
| Other Python runtime packages | Review installed package metadata and preserve their notices if distributing vendored dependencies. The lock includes Certifi under MPL-2.0 and packages under BSD, Apache, MIT and other permissive terms. The project wheel does not vendor the Python dependency tree. |
| React, React DOM, Scheduler, Fancy Canvas | MIT |
| TradingView Lightweight Charts | Apache-2.0. Chart attribution is enabled, and the frontend build includes the upstream notice and license. |
| Lucide React | ISC with the packaged upstream Feather MIT notice |
| Atkinson Hyperlegible Mono, Host Grotesk | SIL Open Font License 1.1. The frontend build ships fonts and their notices. |
| Hallmark and synthetic assets | The design workflow produced project CSS and used the library assets above. Project fixtures generate synthetic market observations and fictional disclosures. Use synthetic-only screenshots and review the applicable rights for any newly added visual assets before distribution. |

The built frontend includes [third-party notices](../frontend/public/THIRD_PARTY_NOTICES.txt). The embedded TradingView attribution links to the upstream provider. [TradingView attribution requirements](https://tradingview.github.io/lightweight-charts/docs/5.0)

## Market and disclosure data

- **Market and research data.** Check the specific account, feed, purpose, and written terms. Local acquisition and private statistical-analysis permissions are distinct from release rights for samples, charts, trained artifacts, or derived evaluation results. Public examples use synthetic data. [Alpaca market-data plans](https://docs.alpaca.markets/us/docs/about-market-data-api) · [Massive Market Data Terms](https://www.massive.com/legal/market-data-terms-of-service)
- **SEC filings.** SEC fair-access guidance calls for an identified User-Agent and currently states a maximum of 10 requests per second across automated access. The acquisition process paces one request every half-second, with a local request ceiling and stop behavior on denial or throttling. EDGAR access does not establish publication rights to every issuer-supplied document or attachment. Link to the original record and preserve source attribution. [SEC API documentation](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) · [SEC Webmaster FAQ](https://www.sec.gov/about/webmaster-frequently-asked-questions)
- **Financial news.** The demonstration uses fictional disclosures and news fixtures. Live news collection and republication require separately established provider, source, and storage rights. An API subscription or publicly accessible URL does not establish permission to republish the material.

## Release toolchain

The machine's earlier uv and Node versions preceded upstream build-tool security fixes. The release workflow pins uv 0.13.10 and Node.js 26.13.1, with security-patched managed Python 3.12.16 and 3.13.18 in the build matrix. The local verification uses an isolated installation of the patched tools. Installation remains a separate networked step before the loopback-only demo. [uv 0.13.10](https://github.com/astral-sh/uv/releases/tag/0.13.10) · [Node.js November security release](https://nodejs.org/en/blog/vulnerability/november-2026-security-releases/)

## Source-code license decision

The owner approved MIT for original application source in this public distribution. Third-party components retain their own terms. [Release license scope](launch/license-scope.md) [MIT text](https://opensource.org/license/mit) · [Apache-2.0 text](https://www.apache.org/licenses/LICENSE-2.0)
