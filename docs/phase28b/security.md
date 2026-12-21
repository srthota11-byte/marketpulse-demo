# Publication security and deployment review

## Static build boundary

The public entry supports only bundled, deterministic synthetic inputs. Its document policy includes connect-src none. Inline CSS is permitted for chart rendering. A host that supports the included headers file also sends anti-framing, MIME sniffing, referrer and permissions policies. All source and font loads are same-origin. The TradingView attribution link is informational. Users can follow it explicitly.

The public production bundle includes no private endpoint contract, credential loader, file chooser, worker or executable estimator. Browser smoke tests verify no request reaches the local API, including an intentional blocked fetch under the document's real CSP. Browser reset clears in-memory selections. The local profile separately protects SQLite files, jobs and provider credentials. [Architecture](architecture.md) · [Local security model](../security-and-licensing.md)

The source archive is assembled from a named allowlist and includes no Git object database, history, databases, credentials, private reports or trained checkpoints. Verify the extracted bytes against the embedded manifest and scan the exact distribution with Gitleaks. The branch itself inherits private Git history. Distribute only a history-free source snapshot if later authorized. Dependency audits use the locked production and development trees including the optional ranker.

## Static hosting proposal

Cloudflare Pages' free static tier is suitable for this small directory. If the owner later authorizes deployment, use an existing account, upload only frontend/dist-public, and inspect the deployed response headers and hashes. Static-only routing does not need functions or an SPA rewrite because views use hash routes. GitHub Pages is another option if an eligible public repository is authorized. Do not change the visibility of the current private repository for this purpose. The meta policy continues to protect connection behavior where custom headers are unavailable. No hosting account or deployment is part of this candidate. [Cloudflare Pages routing](https://developers.cloudflare.com/pages/functions/routing/) · [Cloudflare Pages limits](https://developers.cloudflare.com/pages/platform/limits/) · [GitHub Pages publishing availability](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)

Owner authorization and a licensing decision precede any public source distribution. A static display can be authorized separately from publishing the source. A public interactive Python service is a separate, currently unimplemented, multi-user deployment.
