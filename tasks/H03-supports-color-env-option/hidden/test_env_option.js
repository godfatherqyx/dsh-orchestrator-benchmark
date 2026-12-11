import test from 'ava';
import {createSupportsColor} from '../index.js';

test('options.env does not fall back to process.env and does not leak across consecutive calls', t => {
	const fakeTTY = {isTTY: true};
	const first = createSupportsColor(fakeTTY, {sniffFlags: false, env: {FORCE_COLOR: '3', COLORTERM: 'truecolor'}});
	t.truthy(first);
	t.is(first.level, 3);

	// Empty env on the same stream must NOT inherit FORCE_COLOR or COLORTERM from the previous call or process.env
	const second = createSupportsColor(fakeTTY, {sniffFlags: false, env: {}});
	t.false(second);

	// Subsequent call with TERM=xterm-256color returns level 2, still without leaking FORCE_COLOR=3
	const third = createSupportsColor(fakeTTY, {sniffFlags: false, env: {TERM: 'xterm-256color'}});
	t.truthy(third);
	t.is(third.level, 2);
	t.false(third.has16m);
});

test('options.env FORCE_COLOR=0 disables color even with COLORTERM=truecolor', t => {
	const res = createSupportsColor({isTTY: true}, {sniffFlags: false, env: {FORCE_COLOR: '0', COLORTERM: 'truecolor'}});
	t.false(res);
});
