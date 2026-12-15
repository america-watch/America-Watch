// Private subprocess. Only the parent validator should read stdout.
import {getLlama, LlamaChatSession} from "node-llama-cpp";
import {readFileSync} from "node:fs";

const input = JSON.parse(readFileSync(0, "utf8"));
const llama = await getLlama({gpu: false, build: "never"});
const model = await llama.loadModel({modelPath: process.argv[2]});
const context = await model.createContext({contextSize: 4096, threads: 3});
const session = new LlamaChatSession({
    contextSequence: context.getSequence(),
    systemPrompt: input.prompt.replace("title", "見出し").replace("summary", "要約").replace("body", "本文"),
});
const grammar = await llama.createGrammarForJsonSchema({
    type: "object",
    properties: {
        見出し: {type: "string"},
        要約: {type: "string"},
        本文: {type: "array", items: {type: "string"}, minItems: 1, maxItems: 2},
    },
});
const request = JSON.stringify({原文: input.text}) + "\n上記の資料を日本語で報道してください。";
const result = JSON.parse(await session.prompt(request, {grammar, maxTokens: 480, temperature: 0}));
console.log(JSON.stringify({title: result.見出し, summary: result.要約, body: result.本文}));
