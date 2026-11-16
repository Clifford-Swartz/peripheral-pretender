'use strict';
// MPLAB may prefix uint8_t with a character label; wider types use hex.
function debuggerInteger(value){
 const text=String(value),hex=/\b0x([0-9a-f]+)\b/i.exec(text);
 if(hex)return Number.parseInt(hex[1],16);
 const decimal=/(?:^|;)\s*(-?\d+)\b/.exec(text);
 return decimal?Number(decimal[1]):undefined;
}
module.exports={debuggerInteger};
