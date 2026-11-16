'use strict';
const assert=require('node:assert/strict');
const {debuggerInteger}=require('./hardware-values');
for(const [text,value]of [['LF; 0x0A',10],['\\n; 0xa',10],['NAK; 0x15',21],['0x03b8',952],['0x0BB8',3000],['3000',3000],['label; 952',952],['-1',-1],['unavailable',undefined]])assert.equal(debuggerInteger(text),value);
console.log('PASS: physical debugger integer formats include character labels, wide hex, decimal and unavailable values.');
