import process from 'node:process';
import test from 'ava';
import {createSupportsColor} from '../index.js';

test('maxLevel clamps detected level down and keeps flags consistent', t => {
	const origForce = process.env.FORCE_COLOR;
	process.env.FORCE_COLOR = '3';
	try {
		const clamped1 = createSupportsColor({isTTY: true}, {sniffFlags: false, maxLevel: 1});
		t.deepEqual(clamped1, {level: 1, hasBasic: true, has256: false, has16m: false});

		const clamped2 = createSupportsColor({isTTY: true}, {sniffFlags: false, maxLevel: 2});
		t.deepEqual(clamped2, {level: 2, hasBasic: true, has256: true, has16m: false});

		const clamped0 = createSupportsColor({isTTY: true}, {sniffFlags: false, maxLevel: 0});
		t.false(clamped0);

		const unclamped = createSupportsColor({isTTY: true}, {sniffFlags: false});
		t.deepEqual(unclamped, {level: 3, hasBasic: true, has256: true, has16m: true});
	} finally {
		if (origForce === undefined) {
			delete process.env.FORCE_COLOR;
		} else {
			process.env.FORCE_COLOR = origForce;
		}
	}
});

test('maxLevel does not invent color when stream has no color support', t => {
	const origForce = process.env.FORCE_COLOR;
	const origTerm = process.env.TERM;
	delete process.env.FORCE_COLOR;
	process.env.TERM = 'dumb';
	try {
		const res = createSupportsColor({isTTY: false}, {sniffFlags: false, maxLevel: 2});
		t.false(res);
	} finally {
		if (origForce === undefined) {
			delete process.env.FORCE_COLOR;
		} else {
			process.env.FORCE_COLOR = origForce;
		}
		if (origTerm === undefined) {
			delete process.env.TERM;
		} else {
			process.env.TERM = origTerm;
		}
	}
});
