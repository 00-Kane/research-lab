// Run with node --test tests/critic-codex.test.js. All host tools are fakes.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const adapter = vm.runInNewContext(fs.readFileSync(path.join(__dirname,
    "../distribution/research-lab/references/critic-codex.js"), "utf8"));

function client() {
    const calls = [];
    const wrap = obj => ({content:[{text:JSON.stringify(obj)}]});
    const thread = id => ({id, kind:"codex", hostId:"local", cwd:"p",
        status:id === "busy" ? "active" : "idle", title:"private"});
    return {calls, api:{
        mcp__codex_app__list_projects: async () => wrap({projects:[
            {projectKind:"local", hostId:"local", projectId:"1", path:"p", rootPaths:["p","p"]}]}),
        mcp__codex_app__list_threads: async ({cursor}) => wrap(cursor ?
            {threads:[thread("self"), thread("busy")]} : {threads:[thread("old")], nextCursor:"2"}),
        mcp__codex_app__read_thread: async ({threadId}) => wrap({thread:thread(threadId)}),
        mcp__codex_app__fork_thread: async ({threadId}) => wrap({threadId:"copy-"+threadId,sourceThreadId:threadId}),
        mcp__codex_app__send_message_to_thread: async ({threadId}) => {
            calls.push(threadId);
            return wrap({threadId});
        },
        mcp__codex_app__create_thread: async ({target}) => {
            calls.push(target.projectId);
            return wrap({threadId:"new"});
        },
    }};
}

test("local metadata only, history pages, no sends", async () => {
    const {calls, api} = client();
    const result = await adapter(api, {action:"catalog", self:"self"});
    assert.equal(result.threads.length, 2);
    assert.equal(result.roots.length, 1);
    assert.equal(JSON.stringify(result).includes("private"), false);
    assert.equal(calls.length, 0);
});

test("explicit scope, busy and unavailable agents, ambiguous delivery", async () => {
    const {calls, api} = client();
    const catalog = await adapter(api, {action:"catalog", self:"self"});
    const request = {action:"dispatch", catalog, self:"self", approvedRoots:["p"],
        approvedThreads:["old","busy"], batch:[
            {id:"1", root:"p", role:"experience", thread:"old", prompt:"A"},
            {id:"2", root:"p", role:"experience", thread:"busy", prompt:"B"},
            {id:"3", root:"p", role:"independent", prompt:"C"},
            {id:"4", root:"other", role:"independent", prompt:"D"},
        ]};
    await assert.rejects(adapter(api, request));
    assert.equal(calls.length, 0);
    request.ownerAuthorized = true;
    const results = await adapter(api, request);
    assert.deepEqual(Array.from(results, r => r.state), ["sent","sent","sent","failed"]);
    assert.deepEqual(calls.sort(), ["1","copy-busy","copy-old"]);
    api.mcp__codex_app__send_message_to_thread = async () => { throw Error("timeout"); };
    assert.equal((await adapter(api, request))[0].state, "uncertain");
});


async function forkCase({initial="active", live="active", forkId="copy", copyStatus="idle",
                         parent="busy", fail=false, required=false}={}) {
    const {api} = client();
    const sends = [], forks = [];
    api.mcp__codex_app__read_thread = async ({threadId:id}) => ({structuredContent:{thread:{
        id, cwd:"p", hostId:"local", status:{type:id === "busy" ? live : copyStatus},
        forkedFromId:id === "busy" ? null : parent,
    }}});
    api.mcp__codex_app__fork_thread = async ({threadId, environment}) => {
        forks.push([threadId, environment.type]);
        return {structuredContent:{threadId:forkId}};
    };
    api.mcp__codex_app__send_message_to_thread = async ({threadId, prompt}) => {
        sends.push([threadId,prompt]);
        if (fail) throw Error("timeout");
        return {structuredContent:{threadId}};
    };
    const [receipt] = await adapter(api, {action:"dispatch", ownerAuthorized:true, self:"self",
        catalog:{threads:[{id:"busy",status:initial,cwd:"p"},{id:"known",status:"idle",cwd:"p"}]},
        approvedRoots:["p"], approvedThreads:["busy"],
        batch:[{id:"job",thread:"busy",root:"p",role:"experience",forkRequired:required,prompt:"audit"}]});
    return {sends, forks, receipt};
}

test("always fork, including idle sessions and older plans", async () => {
    for (const options of [{}, {initial:"idle"}, {live:"idle"}, {initial:"idle",live:"idle"},
                           {initial:"notLoaded",live:"notLoaded"}]) {
        const {sends, forks, receipt} = await forkCase(options);
        assert.deepEqual(forks, [["busy","same-directory"]]);
        assert.deepEqual(sends.map(s => s[0]), ["copy"]);
        assert.match(sends[0][1], /Не продолжай исходную задачу.*\naudit/u);
        assert.deepEqual([receipt.state,receipt.thread,receipt.via], ["sent","copy","fork"]);
    }
});

test("an unavailable or unverified fork never falls back to the working session", async () => {
    for (const options of [{forkId:"busy"}, {forkId:"self"}, {forkId:"known"}, {forkId:null},
                           {copyStatus:"active"}, {parent:"other"}, {live:"error"}]) {
        const {sends,receipt} = await forkCase(options);
        assert.deepEqual(sends, []);
        assert.equal(receipt.state, "failed");
        assert.equal(receipt.thread, undefined);
    }
    const {sends,receipt} = await forkCase({fail:true});
    assert.deepEqual(sends.map(s => s[0]), ["copy"]);
    assert.deepEqual([receipt.state,receipt.thread,receipt.via], ["uncertain","copy","fork"]);
});


test("archive verified completed audits only, never source chats or reused sessions", async () => {
    const run = "a".repeat(32);
    const ids = ["fork","new","source","known","self","working","followup","no-proof","bad-report"];
    const candidates = ids.map((thread,i) => ({thread,job:String(i).repeat(32),
        via:thread === "new" ? "independent" : "fork"}));
    const created = candidates.map(t => ({...t,created:t.thread !== "no-proof",state:"sent",turn:"start"}));
    const archived = [];
    const api = {
        mcp__codex_app__read_thread: async ({threadId:id}) => {
            const job = candidates.find(t => t.thread === id).job;
            return {structuredContent:{
                thread:{hostId:"local",id,title:"Research Lab Critic · "+job.slice(0,8),
                    status:{type:id === "working" ? "active" : "idle"}},
                page:{hasMore:id !== "new"},
                turns:[{status:"completed",id:id === "followup" ? "other" : "start",
                    items:[{type:"commandExecution",command:id === "bad-report" ? "other" : run+"/"+job}]}],
            }};
        },
        mcp__codex_app__set_thread_archived: async ({threadId,archived:flag}) => {
            if (flag) archived.push(threadId);
            return {structuredContent:{ok:true}};
        },
    };
    const req = {action:"archive",plan:{run,sources:["source"],candidates},created,
        self:"self",catalog:{threads:[{id:"known"}]}};
    await assert.rejects(adapter(api, req));
    const results = await adapter(api, {...req,ownerAuthorized:true});
    assert.deepEqual(archived, ["fork","new"]);
    assert.equal(results.filter(x => x.state === "archived").length, 2);
});
