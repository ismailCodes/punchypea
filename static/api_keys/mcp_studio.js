/* PunchyPea MCP & AI Studio client interactivity (strict CSP compliant). */
(function () {
    "use strict";

    function loadStudioPayload() {
        var el = document.getElementById("mcp-studio-data");
        if (!el) return null;
        try {
            return JSON.parse(el.textContent || "{}");
        } catch (_e) {
            return null;
        }
    }

    function getCookie(name) {
        var value = "; " + document.cookie;
        var parts = value.split("; " + name + "=");
        if (parts.length === 2) return parts.pop().split(";").shift();
        return "";
    }

    function copyText(text, btn) {
        if (!navigator.clipboard) return;
        navigator.clipboard.writeText(text).then(function () {
            if (!btn) return;
            var prev = btn.textContent;
            btn.textContent = "Copied!";
            setTimeout(function () {
                btn.textContent = prev;
            }, 1400);
        });
    }

    function buildClientSnippet(clientKey, authMode, payload, tokenValue) {
        var mcpUrl = payload.mcpUrl || "https://studio.example.com/api/v1/mcp/";
        var bareMcpUrl = mcpUrl.replace(/\/$/, "");
        var bearer = tokenValue || "bb_studio_YOUR_API_KEY";

        if (authMode === "oauth") {
            if (clientKey === "claude_desktop") {
                return JSON.stringify(
                    {
                        note: "Add PunchyPea as a Custom Connector in Claude Desktop -> Settings -> Connectors",
                        connectorName: "PunchyPea Studio",
                        remoteMcpServerUrl: bareMcpUrl,
                        authFlow: "OAuth 2.1 + PKCE (auto-discovered via /.well-known/oauth-protected-resource)",
                    },
                    null,
                    2
                );
            }
            if (clientKey === "claude_code") {
                return "claude mcp add --transport http punchypea " + bareMcpUrl + "\n# Then run /mcp in Claude Code and complete OAuth sign-in.";
            }
            if (clientKey === "cursor") {
                return JSON.stringify(
                    {
                        mcpServers: {
                            punchypea: {
                                url: bareMcpUrl,
                            },
                        },
                    },
                    null,
                    2
                );
            }
            if (clientKey === "codex") {
                return '[mcp_servers.punchypea]\nurl = "' + bareMcpUrl + '"';
            }
            return JSON.stringify(
                {
                    mcpServers: {
                        punchypea: {
                            serverUrl: bareMcpUrl,
                        },
                    },
                },
                null,
                2
            );
        }

        // API key bearer configs
        if (clientKey === "claude_desktop") {
            return JSON.stringify(
                {
                    mcpServers: {
                        punchypea: {
                            command: "npx",
                            args: [
                                "-y",
                                "mcp-remote",
                                bareMcpUrl,
                                "--header",
                                "Authorization: Bearer " + bearer,
                            ],
                        },
                    },
                },
                null,
                2
            );
        }
        if (clientKey === "claude_code") {
            return (
                "claude mcp add --transport http punchypea " +
                bareMcpUrl +
                ' \\\n  --header "Authorization: Bearer ' +
                bearer +
                '"'
            );
        }
        if (clientKey === "cursor") {
            return JSON.stringify(
                {
                    mcpServers: {
                        punchypea: {
                            url: bareMcpUrl,
                            headers: {
                                Authorization: "Bearer " + bearer,
                            },
                        },
                    },
                },
                null,
                2
            );
        }
        if (clientKey === "codex") {
            return (
                '[mcp_servers.punchypea]\nurl = "' +
                bareMcpUrl +
                '"\nbearer_token_env_var = "PUNCHYPEA_API_KEY"\n\n' +
                "# export PUNCHYPEA_API_KEY=" +
                bearer
            );
        }
        return JSON.stringify(
            {
                mcpServers: {
                    punchypea: {
                        serverUrl: bareMcpUrl,
                        headers: {
                            Authorization: "Bearer " + bearer,
                        },
                    },
                },
            },
            null,
            2
        );
    }

    function initCopyButtons() {
        document.addEventListener("click", function (ev) {
            var btn = ev.target.closest("[data-copy-target]");
            if (btn) {
                var targetId = btn.getAttribute("data-copy-target");
                var target = document.getElementById(targetId);
                if (target) copyText(target.textContent.trim(), btn);
                return;
            }
            var rawBtn = ev.target.closest("[data-copy-value]");
            if (rawBtn) {
                copyText(rawBtn.getAttribute("data-copy-value") || "", rawBtn);
            }
        });
    }

    function initClientConfigs(payload) {
        var pre = document.getElementById("mcp-config-output");
        if (!pre) return;

        var activeClient = "claude_desktop";
        var activeAuth = "oauth";
        var tokenInput = document.getElementById("mcp-config-token-input");
        var revealed = document.getElementById("reveal-token");
        if (revealed && tokenInput && !tokenInput.value) {
            tokenInput.value = revealed.textContent.trim();
            activeAuth = "apikey";
        }

        function refresh() {
            var tokenVal = tokenInput ? tokenInput.value.trim() : "";
            pre.textContent = buildClientSnippet(activeClient, activeAuth, payload, tokenVal);

            document.querySelectorAll("[data-config-client]").forEach(function (el) {
                var isMatch = el.getAttribute("data-config-client") === activeClient;
                el.classList.toggle("bg-indigo-600", isMatch);
                el.classList.toggle("text-white", isMatch);
                el.classList.toggle("border-indigo-600", isMatch);
            });
            document.querySelectorAll("[data-config-auth]").forEach(function (el) {
                var isMatch = el.getAttribute("data-config-auth") === activeAuth;
                el.classList.toggle("bg-slate-900", isMatch);
                el.classList.toggle("text-white", isMatch);
            });
            var tokenWrap = document.getElementById("mcp-config-token-wrap");
            if (tokenWrap) {
                tokenWrap.classList.toggle("hidden", activeAuth !== "apikey");
            }
        }

        document.querySelectorAll("[data-config-client]").forEach(function (btn) {
            btn.addEventListener("click", function () {
                activeClient = btn.getAttribute("data-config-client") || "claude_desktop";
                refresh();
            });
        });
        document.querySelectorAll("[data-config-auth]").forEach(function (btn) {
            btn.addEventListener("click", function () {
                activeAuth = btn.getAttribute("data-config-auth") || "oauth";
                refresh();
            });
        });
        if (tokenInput) {
            tokenInput.addEventListener("input", refresh);
        }
        refresh();
    }

    function initExplorer(payload) {
        var searchInput = document.getElementById("mcp-explorer-search");
        var catFilter = document.getElementById("mcp-explorer-category");
        var accessFilter = document.getElementById("mcp-explorer-access");
        var detailTitle = document.getElementById("mcp-inspector-title");
        var detailMeta = document.getElementById("mcp-inspector-meta");
        var detailSchema = document.getElementById("mcp-inspector-schema");
        var detailPrompt = document.getElementById("mcp-inspector-prompt");
        var trySandboxBtn = document.getElementById("mcp-inspector-try");
        if (!searchInput || !detailSchema) return;

        var toolsByName = {};
        (payload.tools || []).forEach(function (t) {
            toolsByName[t.name] = t;
        });

        function applyFilter() {
            var q = (searchInput.value || "").trim().toLowerCase();
            var cat = catFilter ? catFilter.value : "all";
            var acc = accessFilter ? accessFilter.value : "all";
            var cards = document.querySelectorAll("[data-tool-card]");
            var visibleCount = 0;
            cards.forEach(function (card) {
                var name = (card.getAttribute("data-tool-name") || "").toLowerCase();
                var text = (card.getAttribute("data-tool-search") || "").toLowerCase();
                var cardCat = card.getAttribute("data-tool-category") || "";
                var isReadOnly = card.getAttribute("data-tool-readonly") === "true";
                var isDestructive = card.getAttribute("data-tool-destructive") === "true";

                var matchesQ = !q || name.indexOf(q) !== -1 || text.indexOf(q) !== -1;
                var matchesCat = cat === "all" || cardCat === cat;
                var matchesAcc =
                    acc === "all" ||
                    (acc === "read" && isReadOnly) ||
                    (acc === "write" && !isReadOnly && !isDestructive) ||
                    (acc === "destructive" && isDestructive);
                var show = matchesQ && matchesCat && matchesAcc;
                card.classList.toggle("hidden", !show);
                if (show) visibleCount += 1;
            });
            var counter = document.getElementById("mcp-explorer-match-count");
            if (counter) counter.textContent = visibleCount + " tools shown";
        }

        function selectTool(name) {
            var t = toolsByName[name];
            if (!t) return;
            if (detailTitle) detailTitle.textContent = t.name;
            if (detailMeta) {
                var perms = (t.required_permissions || []).join(", ") || "Membership read";
                var hint = t.destructive ? "Destructive write" : t.read_only ? "Read-only" : "Mutation";
                detailMeta.textContent = t.category_label + " · " + hint + " · Gate: " + perms;
            }
            detailSchema.textContent = JSON.stringify(t.input_schema || {}, null, 2);
            if (detailPrompt) {
                detailPrompt.textContent = t.example_prompt || "Call " + t.name + " via MCP tools/call.";
            }
            if (trySandboxBtn) {
                if (t.read_only) {
                    trySandboxBtn.classList.remove("hidden");
                    trySandboxBtn.setAttribute("data-sandbox-prefill-tool", t.name);
                } else {
                    trySandboxBtn.classList.add("hidden");
                }
            }
            document.querySelectorAll("[data-tool-card]").forEach(function (c) {
                c.classList.toggle("ring-2", c.getAttribute("data-tool-name") === name);
                c.classList.toggle("ring-indigo-500", c.getAttribute("data-tool-name") === name);
            });
        }

        searchInput.addEventListener("input", applyFilter);
        if (catFilter) catFilter.addEventListener("change", applyFilter);
        if (accessFilter) accessFilter.addEventListener("change", applyFilter);

        document.querySelectorAll("[data-tool-card]").forEach(function (card) {
            card.addEventListener("click", function () {
                selectTool(card.getAttribute("data-tool-name") || "");
            });
        });

        applyFilter();
        if ((payload.tools || []).length > 0) {
            selectTool(payload.tools[0].name);
        }
    }

    function initSandbox(payload) {
        var form = document.getElementById("mcp-sandbox-form");
        if (!form) return;
        var modeSel = document.getElementById("mcp-sandbox-mode");
        var toolWrap = document.getElementById("mcp-sandbox-tool-wrap");
        var resWrap = document.getElementById("mcp-sandbox-resource-wrap");
        var toolSel = document.getElementById("mcp-sandbox-tool");
        var argsBox = document.getElementById("mcp-sandbox-args");
        var resSel = document.getElementById("mcp-sandbox-resource");
        var outPre = document.getElementById("mcp-sandbox-output");
        var statusEl = document.getElementById("mcp-sandbox-status");
        var runBtn = document.getElementById("mcp-sandbox-run");
        var sandboxUrl = form.getAttribute("data-sandbox-url");

        function toggleMode() {
            var isRes = modeSel && modeSel.value === "resource";
            if (toolWrap) toolWrap.classList.toggle("hidden", isRes);
            if (resWrap) resWrap.classList.toggle("hidden", !isRes);
        }
        if (modeSel) modeSel.addEventListener("change", toggleMode);
        toggleMode();

        var sampleArgsByTool = {
            search_shot_inspiration: { query: "neon", provider: "curated", limit: 4 },
            search_workspace_content: { query: "launch", limit: 5 },
            get_cross_workspace_agenda: { days: 14 },
            list_workspaces: { include_counts: true },
        };
        if (toolSel) {
            toolSel.addEventListener("change", function () {
                var preset = sampleArgsByTool[toolSel.value] || {};
                if (argsBox) argsBox.value = JSON.stringify(preset, null, 2);
            });
        }

        document.addEventListener("click", function (ev) {
            var prefillBtn = ev.target.closest("[data-sandbox-prefill-tool]");
            if (!prefillBtn) return;
            var targetTool = prefillBtn.getAttribute("data-sandbox-prefill-tool");
            var sandboxTab = document.querySelector("[data-studio-tab='sandbox']");
            if (sandboxTab) sandboxTab.click();
            if (modeSel) modeSel.value = "tool";
            toggleMode();
            if (toolSel && targetTool) {
                toolSel.value = targetTool;
                if (argsBox) argsBox.value = JSON.stringify(sampleArgsByTool[targetTool] || {}, null, 2);
            }
        });

        form.addEventListener("submit", function (ev) {
            ev.preventDefault();
            if (!sandboxUrl) return;
            var mode = modeSel ? modeSel.value : "tool";
            var reqBody = { mode: mode };
            if (mode === "resource") {
                reqBody.resource_uri = resSel ? resSel.value : "";
            } else {
                reqBody.tool_name = toolSel ? toolSel.value : "";
                try {
                    reqBody.arguments = JSON.parse((argsBox && argsBox.value) || "{}");
                } catch (_err) {
                    if (statusEl) statusEl.textContent = "Invalid JSON arguments";
                    return;
                }
            }

            if (runBtn) runBtn.disabled = true;
            if (statusEl) statusEl.textContent = "Running...";
            var csrfInput = form.querySelector("input[name='csrfmiddlewaretoken']");
            var csrf = (csrfInput && csrfInput.value) || getCookie("csrftoken");

            fetch(sandboxUrl, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": csrf,
                },
                body: JSON.stringify(reqBody),
                credentials: "same-origin",
            })
                .then(function (resp) {
                    return resp.json().then(function (data) {
                        return { status: resp.status, data: data };
                    });
                })
                .then(function (res) {
                    if (statusEl) {
                        if (res.data && res.data.ok) {
                            statusEl.textContent = "200 OK · " + (res.data.elapsed_ms || 0) + " ms";
                        } else {
                            statusEl.textContent = "HTTP " + res.status + " · " + ((res.data && res.data.error) || "Error");
                        }
                    }
                    if (outPre) outPre.textContent = JSON.stringify(res.data, null, 2);
                })
                .catch(function (err) {
                    if (statusEl) statusEl.textContent = "Network error";
                    if (outPre) outPre.textContent = String(err);
                })
                .finally(function () {
                    if (runBtn) runBtn.disabled = false;
                });
        });
    }

    document.addEventListener("DOMContentLoaded", function () {
        var payload = loadStudioPayload() || {};
        initCopyButtons();
        initClientConfigs(payload);
        initExplorer(payload);
        initSandbox(payload);
    });
})();
