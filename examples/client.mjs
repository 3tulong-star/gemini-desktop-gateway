// Optional example. Install the openai client in your own Node.js project.
import {execFileSync} from 'node:child_process';
import OpenAI from 'openai';

const client = new OpenAI({
  baseURL: 'http://127.0.0.1:8765/v1',
  apiKey: execFileSync('gemini-gateway', ['token'], {encoding: 'utf8'}).trim(),
  maxRetries: 0,
  timeout: 360000,
});
const response = await client.chat.completions.create({
  model: 'neon-medium',
  messages: [{role: 'user', content: 'There are 21 pines and 12 elms. Count all trees.'}],
  stream: true,
  response_format: {
    type: 'json_schema',
    json_schema: {
      name: 'trees',
      strict: true,
      schema: {
        type: 'object',
        properties: {total: {type: 'integer'}},
        required: ['total'],
        additionalProperties: false,
      },
    },
  },
});
for await (const part of response) process.stdout.write(part.choices[0].delta.content ?? '');
process.stdout.write('\n');
