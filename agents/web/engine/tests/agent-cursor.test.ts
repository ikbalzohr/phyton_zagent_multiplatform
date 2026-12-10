import test from 'node:test';
import assert from 'node:assert/strict';
import {
  AGENT_CURSOR_ELEMENT_ID,
  AGENT_CURSOR_INIT_SCRIPT,
  installAgentCursor,
  isAgentCursorEnabled,
  setAgentCursorVisible,
} from '../src/browser/AgentCursor.js';

test('agent cursor: enabled by default, off when showAgentCursor is false', () => {
  assert.equal(isAgentCursorEnabled({}), true);
  assert.equal(isAgentCursorEnabled({ showAgentCursor: true }), true);
  assert.equal(isAgentCursorEnabled({ showAgentCursor: false }), false);
});

test('agent cursor: init script defines the cursor element and visibility hook', () => {
  assert.ok(AGENT_CURSOR_INIT_SCRIPT.includes(AGENT_CURSOR_ELEMENT_ID));
  assert.ok(AGENT_CURSOR_INIT_SCRIPT.includes('__zagentSetCursorVisible'));
  assert.ok(AGENT_CURSOR_INIT_SCRIPT.includes('mousemove'));
  assert.ok(AGENT_CURSOR_INIT_SCRIPT.includes('mousedown'));
  assert.ok(AGENT_CURSOR_INIT_SCRIPT.includes('pointer-events:none'));
});

test('agent cursor: install calls addInitScript and evaluate on the page', async () => {
  const calls: string[] = [];
  const page = {
    addInitScript: async (script: string) => {
      calls.push('addInitScript:' + (script.includes(AGENT_CURSOR_ELEMENT_ID) ? 'id' : 'missing'));
    },
    evaluate: async () => {
      calls.push('evaluate');
    },
  };
  await installAgentCursor(page as never, true);
  assert.ok(calls.some((c) => c.startsWith('addInitScript:id')));
  assert.ok(calls.includes('evaluate'));
});

test('agent cursor: install is a no-op when disabled', async () => {
  let called = 0;
  const page = {
    addInitScript: async () => { called++; },
    evaluate: async () => { called++; },
  };
  await installAgentCursor(page as never, false);
  assert.equal(called, 0);
});

test('agent cursor: setAgentCursorVisible evaluates with the visibility flag', async () => {
  let seen: unknown;
  const page = {
    evaluate: async (_fn: unknown, arg: unknown) => { seen = arg; },
  };
  await setAgentCursorVisible(page as never, false);
  assert.deepEqual(seen, { visible: false, id: AGENT_CURSOR_ELEMENT_ID });
});
