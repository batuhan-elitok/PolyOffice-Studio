# PolyOffice — Repository instructions

Read POLYOFFICE_MASTER_SPEC.md before making architectural decisions. Preserve user constraints. Keep docs/STATUS.md and docs/DECISIONS.md current; separate confirmed observations from proposals. Work in small verifiable changes. Never claim live provider functionality unless tested; use mock tests for failure simulation. Do not add API billing, purchase credits, collect browser session cookies, bypass quota, store secrets in logs, or switch accounts automatically. Use official integration paths only. Do not expose broad filesystem/network access by default. Never enable unreviewed Skills or modify the running production app. Ask for user action only for genuinely necessary authentication, approvals or irreversible actions. Run tests and report commands/results/limitations before completion. First task: feasibility and architecture skeleton, not full app.


v0.9.8: docs/V0.9.8.md is the current release boundary. Do not use a local attestation as machine-verified provider evidence; do not unblock normal live inference. The explicit fixed BLUE diagnostic is a separate one-call user-operated pilot, not an office unlock. No model calls in automated tests.


v0.9.8.1: See docs/V0.9.8.1.md. Do not replay the uncertain BLUE request. New minimal diagnostic requires fresh explicit consent and verified official no-credit controls. No live calls in automated tests.


v0.9.9: docs/V0.9.9.md is current. CLI direct user BLUE succeeded; PolyOffice CLI pilot not yet verified. Keep REST gate closed. CLI separate quota, never interpret SIWC app cap as CLI credit protection. Explicit manual no-credit/zero-balance and included-capacity confirmation per bounded run, no native tool execution or secret logs, no automatic replay, no paid fallback. Run offline tests; live inference only with fresh user approval.


v0.9.9.1: See docs/V0.9.9.1.md for discovery hotfix and test limits. CLI_KONTROL.bat is metadata-only; no inference without existing explicit approval gates.


v0.9.9.2: See docs/V0.9.9.2.md. Do not replay uncertain calls. Keep progress diagnostics free of raw provider content and credentials.


v0.9.9.6: docs/V0.9.9.6.md is the current release boundary. Live management is proposal-only until local explicit human confirmation. No automatic live calls during audit. QA read is not approval. Never loosen spending or account gates or assume read-only is privacy isolation. No production self-modification.


v0.9.9.6.1: docs/V0.9.9.6.1.md is the current release boundary. Direct publication is single-file only; multi-file candidate ZIP is not deployment. Verify selected references; no production self-modification; no new live calls in tests.

v0.9.9.7: docs/V0.9.9.7.md is the current release boundary. Real native CLI and direct SIWC pilot dispatch are closed. Do not unlock by user confirmation, environment setting, fake proof or postflight check. Metadata only; injected synthetic test transports are not live authorization. Self-development preview is inert: never execute or install candidate code on the host, do not treat manifest hashes as authenticated QA or release approval.

v0.9.9.7.1: docs/V0.9.9.7.1.md describes separate Antigravity remediation branch; merge only into a reviewed secure-dev copy. Do not unlock real dispatch or execute candidates. Do not conflate consent slice and total job budget.

v0.9.9.10: See docs/SECURITY_INTEGRATION_REPORT.md and docs/ANTIGRAVITY_STATUS.md. Preserve Windows Stage publication identity and recovery compatibility. Every shipped Python runtime module belongs to the self-development preview trust root. Keep real dispatch and candidate execution disabled.


v0.9.9.12: docs/V0.9.9.12.md güncel sınırdır. Tam runtime güven kökünü koru; gerçek gönderim, aday yürütme ve ücretli fallback kapalı. Windows testlerini önceki sürüm kanıtından ayrı göster.


v0.9.9.13: docs/V0.9.9.13.md güncel sınırdır. ProviderAdapter ortak tur sözleşmesi; Ollama wire yalnız sentetik loopback protokol testi. Yerel süreç/egress, model ve harcama kanıtı doğrulanmadan gerçek gönderim açılmaz. No cloud fallback, no user flag bypass, no candidate execution. Yeni runtime modülleri tam güven kökünde.


v0.9.9.14: docs/V0.9.9.14.md is current. Test bundles are inert, not proof of isolation. Never execute candidate code or enable live provider dispatch without independent acceptance. Keep the full runtime trust-root inventory.

v0.9.9.15: docs/V0.9.9.15.md is current. Paired source/data archives and recovered side-by-side copies are inert; a recovery marker is not runtime acceptance or authorization. No installation, pointer switch, candidate execution or live provider dispatch. Full runtime trust root remains intact. External test claims are unverified even when hashes match.

v0.9.9.16: docs/V0.9.9.16.md is current. Independently revalidate test ZIPs; never execute manifest commands. Docker probe is operator-only, fixed synthetic fixture, trusted preinstalled local engine/image, no pull, no project mounts or credentials. Mock engine results and even fixture_passed are not candidate isolation evidence. Candidate execution, installation, active release switching and live provider dispatch remain blocked. Full runtime trust root includes test_execution.py.


v0.9.9.17: docs/V0.9.9.17.md is current. Basic credential detection retains header and decoded user:password checks. Regenerate old Verilog test bundles, never accept legacy mismatching commands. Stage paired recovery before no-clobber rename; no active release change. Keep all 56 runtime modules protected; no live provider dispatch or candidate execution. Distinguish fixture, real filesystem, Tk/Xvfb, Windows, and actual engine evidence.


v0.9.9.17.1: docs/V0.9.9.17.1.md is current. Initialize migration indexes only in fresh schema transaction or explicit restored copy upgrade. No automatic in-place migration. Preserve Basic short valid unpadded credentials and full 56-module trust root. Distinguish per-batch UI success from incomplete single-process discovery; Windows case-only rename awaits NTFS acceptance. No real provider calls or candidate execution.


v0.9.9.18: docs/V0.9.9.18.md is current. Keep operator-only fixed fixture, trusted local daemon/image, nonce and strict metadata checks. Never execute candidate commands or claim real isolation from mocked engine metadata. Rootless/WSL2 require real target validation. Keep 56-module trust root and all live dispatch/spending/release gates closed.


v0.9.9.18.1: docs/V0.9.9.18.1.md güncel sınırdır. Ana hedef çok ajanlı ofis çalışma döngüsüdür. Aday test ZIP yalnız hazırlık, açık onay ve doğrulanmış kapsam; QA/yayın kararı değişmez. Canlı gönderim, aday yürütme, ücretli fallback ve aktif sürüm geçişi kapalı. Birleşik Tk takılmasını ayrı başarılı koşumlarla gizleme.


v0.9.9.19: docs/V0.9.9.19.md current. Main goal: multi-model AI office. Use explicit FixtureTurnAdapter only in internal tests; never infer production authorization from local protocol, fixture, keep-alive profile or loopback. No real model/identity/API spending, provider fallback, candidate execution or active installation without separate acceptance.


v0.9.9.19.1: docs/V0.9.9.19.1.md current. Required Skills and current task are not optional history. Reject oversized required packets before dispatch; explicit history omission counts are not verification evidence. No live model calls, billing changes, candidate execution or active installation.


v0.9.9.19.2: docs/V0.9.9.19.2.md current. GPT SIWC direct GET catalog and native CLI metadata diagnosis are independent; neither enables dispatch. No policy, credential, billing, OS isolation, candidate execution or production gate changes. Focus next on real GPT/Codex acceptance, not auxiliary feature count.
