/* JAC chat UI: model and tool output are always rendered as text. */
(()=>{
  const vscode=acquireVsCodeApi(), $=id=>document.getElementById(id), list=$('messages');
  let assistant, busy=false, needsKey=true, hasContent=false;
  function surfaces(){
    document.body.classList.toggle('needs-key',needsKey);
    document.body.classList.toggle('connected',!needsKey);
    $('connection').hidden=!needsKey;$('welcome').hidden=needsKey||hasContent;
    list.hidden=needsKey||!hasContent;
  }
  const text=(tag,value,parent)=>{const el=document.createElement(tag);el.textContent=String(value??'');parent.append(el);return el;};
  const scroll=()=>{list.scrollTop=list.scrollHeight;};
  function bubble(role,value){hasContent=true;surfaces();assistant=undefined;const el=document.createElement('article');el.className=role;text('strong',role==='user'?'YOU':role==='error'?'ERROR':'AI ASSISTANT',el);text('pre',value,el);list.append(el);scroll();return el;}
  function render(e){
    if(e.type==='assistant_text_delta'){
      if(!assistant)assistant=bubble('assistant','').querySelector('pre');
      assistant.textContent+=e.text;scroll();return;
    }
    if(e.type==='user'){bubble('user',e.text);return;}
    if(e.type==='error'){if(needsKey){let error=$('connection-error');if(!error){error=text('p','',$('connection'));error.id='connection-error';error.className='error';error.setAttribute('role','alert');}error.textContent=e.message;}else bubble('error',e.message);return;}
    if(e.type==='notice'){assistant=undefined;text('p',e.text,list).className='notice';scroll();return;}
    if(e.type==='tool_use'){
      hasContent=true;surfaces();assistant=undefined;const card=document.createElement('details');card.dataset.call=e.tool_use_id;
      text('summary',e.tool_name.replace(/^mcp__pretender__/,'')+' · running',card);
      text('pre',JSON.stringify(e.args,null,2),card);list.append(card);scroll();return;
    }
    if(e.type==='tool_result'){
      const card=Array.from(list.querySelectorAll('details')).reverse().find(c=>c.dataset.call===e.tool_use_id);
      if(card){card.querySelector('summary').textContent=e.tool_name.replace(/^mcp__pretender__/,'')+(e.is_error?' · failed':' · done');text('pre',e.content,card);card.classList.toggle('error',!!e.is_error);}scroll();return;
    }
    if(e.type==='permission'){
      assistant=undefined;const box=document.createElement('section');box.className='permission';text('strong','Allow '+e.name+'?',box);text('pre',JSON.stringify(e.args,null,2),box);
      for(const [label,allow] of [['Allow',true],['Deny',false]]){const b=text('button',label,box);b.onclick=()=>{vscode.postMessage({type:'permission',id:e.id,allow});box.remove();};}list.append(box);scroll();return;
    }
    if(e.type==='reset'){list.replaceChildren();assistant=undefined;hasContent=false;surfaces();return;}
    if(e.type==='snapshot'){list.replaceChildren();assistant=undefined;hasContent=false;for(const event of e.events)render(event);surfaces();return;}
    if(e.type==='status'){
      busy=e.busy;needsKey=!!e.needsKey;surfaces();$('send').disabled=busy||needsKey||!e.model||!e.trusted;$('stop').hidden=!busy;$('new').disabled=busy;$('configure').disabled=busy;$('model').disabled=busy;$('connect').disabled=busy;
      $('model-label').textContent=e.model?e.model.split('/').pop():'Choose model';$('model').title=e.model||'Choose model';
      $('status').textContent=!e.trusted?'Project trust required':busy?'Working…':e.model?'Ready':'Choose a model';
      if(!busy){for(const box of list.querySelectorAll('.permission'))box.remove();for(const card of list.querySelectorAll('details')){const s=card.querySelector('summary');if(s.textContent.endsWith(' · running'))s.textContent=s.textContent.replace(/ · running$/,' · interrupted');}}
    }
  }
  $('send').onclick=()=>{const value=$('prompt').value.trim();if(!value||busy)return;vscode.postMessage({type:'send',text:value,allowChanges:$('allow').checked});$('prompt').value='';$('allow').checked=false;};
  $('prompt').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();$('send').click();}};
  for(const id of ['configure','model','new','stop','connect','other-provider'])$(id).onclick=()=>vscode.postMessage({type:id});
  for(const button of document.querySelectorAll('[data-prompt]'))button.onclick=()=>{$('prompt').value=button.dataset.prompt;$('prompt').focus();};
  $('open').onchange=()=>{if($('open').value)vscode.postMessage({type:'open',view:$('open').value,beside:true});$('open').value='';};
  window.addEventListener('message',e=>render(e.data));vscode.postMessage({type:'ready'});
})();
