// Codex Desktop tool adapter. Evaluate this function expression only from the
// reviewed skill distribution. No shell, credentials, or API fallback.
(async function criticCodex(tools, request) {
    const statusOf = t => t.status?.type ?? t.status;
    const available = t => ["idle","notLoaded"].includes(statusOf(t));
    async function call(name, args) {
        const result = await tools["mcp__codex_app__" + name](args);
        if (result.isError) throw Error(name);
        return result.structuredContent || JSON.parse(result.content[0].text);
    }
    if (request.action === "catalog") {
        const roots = new Set();
        const threads = new Map();
        for (const p of (await call("list_projects", {})).projects) {
            if (p.hostId === "local" && p.projectKind === "local")
                for (const root of p.rootPaths || [p.path]) if (root) roots.add(root);
        }
        let cursor;
        const seen = new Set();
        do {
            const page = await call("list_threads", {mode:"history", source:"codex",
                hostId:"local", archived:false, limit:50, cursor});
            for (const t of page.threads) {
                if (t.hostId === "local" && t.cwd && t.kind === "codex" && t.id !== request.self)
                    threads.set(t.id, {id:t.id, cwd:t.cwd, status:statusOf(t)});
            }
            cursor = page.nextCursor;
            if (cursor && seen.has(cursor)) throw Error("Repeated history cursor");
            seen.add(cursor);
        } while (cursor);
        return {roots:[...roots], threads:[...threads.values()]};
    }
    if (!["dispatch","archive"].includes(request.action) || request.ownerAuthorized !== true)
        throw Error("Explicit owner request required");
    const existing = new Set(request.catalog.threads.map(t => t.id));
    existing.add(request.self);
    if (request.action === "archive") {
        // Require independent evidence from creation and the locally sealed audit.
        const {run, sources, candidates} = request.plan;
        if (!request.self || !/^[a-f0-9]{32}$/.test(run)) throw Error("Invalid archive request");
        for (const id of sources) existing.add(id);
        const results = [];
        for (const {job,thread,via} of candidates) {
            const proof = request.created.find(p => p.job === job && p.thread === thread &&
                p.created === true && p.state === "sent" && p.via === via);
            let state = "skipped";
            try {
                if (!proof || !thread || existing.has(thread) || !["fork","independent"].includes(via) ||
                    !/^[a-f0-9]{32}$/.test(job)) throw Error("Not a new critic");
                existing.add(thread);
                const info = await call("read_thread", {threadId:thread, turnLimit:1,
                    itemLimit:100, includeOutputs:false, maxOutputCharsPerItem:8000});
                const last = info.turns[0];
                if (info.thread.id !== thread || info.thread.hostId !== "local" ||
                    !available(info.thread) || last?.status !== "completed" ||
                    (proof.turn && proof.turn !== last.id) ||
                    (via === "independent" && (info.page.hasMore ||
                        info.thread.title !== "Research Lab Critic · " + job.slice(0,8))) ||
                    !last.items.some(i => i.type === "commandExecution" &&
                        i.command.includes(run) && i.command.includes(job))) throw Error("Check latest turn");
                state = "uncertain";
                await call("set_thread_archived", {hostId:"local",source:"codex",threadId:thread,archived:true});
                state = "archived";
            } catch { /* Never force archival or use a different destination. */ }
            results.push({job, thread, state});
        }
        return results;
    }
    const ids = new Set();
    const sources = new Set();
    for (const job of request.batch) {
        if (!job.id || ids.has(job.id) || !job.prompt || !job.root ||
            !["experience","independent"].includes(job.role)) throw Error("Invalid batch");
        ids.add(job.id);
        if (job.role === "experience") {
            if (sources.has(job.thread)) throw Error("Duplicate source chat");
            sources.add(job.thread);
        }
    }
    // Each reservation is attempted once. Ambiguous delivery must be checked manually.
    return Promise.all(request.batch.map(async job => {
        let attempted = false;
        const via = job.role === "independent" ? "independent" : "fork";
        let destination, turn;
        try {
            if (!request.approvedRoots.includes(job.root)) throw Error("Outside approved projects");
            if (job.role === "experience") {
                const source = request.catalog.threads.find(t => t.id === job.thread);
                if (!source?.cwd || !job.thread || job.thread === request.self ||
                    !request.approvedThreads.includes(job.thread))
                    throw Error("Outside approved selection");
                const {thread} = await call("read_thread", {threadId:job.thread, includeTurns:false});
                if (thread.hostId !== "local" || thread.id !== job.thread ||
                    thread.cwd !== source.cwd || (!available(thread) && statusOf(thread) !== "active"))
                    throw Error("Unavailable");
                const fork = await call("fork_thread", {threadId:job.thread,
                    environment:{type:"same-directory"}});
                const id = fork.forkedThreadId || fork.newThreadId || fork.thread?.id || fork.threadId;
                if (typeof id !== "string" || !id || existing.has(id) || sources.has(id) ||
                    (fork.sourceThreadId && fork.sourceThreadId !== job.thread)) throw Error("Invalid fork");
                existing.add(id);
                const {thread:copy} = await call("read_thread", {threadId:id, includeTurns:false});
                if (copy.id !== id || copy.hostId !== "local" || copy.cwd !== source.cwd ||
                    !available(copy) || (copy.forkedFromId && copy.forkedFromId !== job.thread))
                    throw Error("Unverified fork");
                destination = id;
                const prompt = "Ты в форке. Не продолжай исходную задачу. " +
                    "Не запускай команды проекта и не меняй его файлы. Не обращайся к исходному чату. " +
                    "В limits отметь форк и возможную неполноту последнего шага.\n" + job.prompt;
                attempted = true;
                const sent = await call("send_message_to_thread", {threadId:destination, prompt});
                turn = sent.turnId;
            } else {
                const matches = (await call("list_projects", {})).projects.filter(p =>
                    p.hostId === "local" && p.projectKind === "local" && p.path === job.root);
                if (matches.length !== 1)
                    throw Error("Use a clean local agent for this folder");
                attempted = true;
                const reply = await call("create_thread", {target:{type:"project",
                    projectId:matches[0].projectId, environment:{type:"local"}},
                    prompt:job.prompt, title:"Research Lab Critic · " + job.id.slice(0,8)});
                destination = reply.threadId || reply.thread?.id;
                if (existing.has(destination) || sources.has(destination)) {
                    destination = undefined;
                    throw Error("Invalid new thread");
                }
                existing.add(destination);
            }
            return {job:job.id, state:destination ? "sent" : "uncertain", thread:destination, via,
                created:Boolean(destination), turn};
        } catch {
            return {job:job.id, state:attempted ? "uncertain" : "failed", thread:destination, via};
        }
    }));
})
