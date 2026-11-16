/* JAC chat UI: model and tool output are always rendered as text. */
(()=>{
  const vscode=acquireVsCodeApi(), $=id=>document.getElementById(id), list=$('messages');
  let assistant, busy=false, needsKey=true, hasContent=false;
  let catalog=[], modelId='', loadingModels=false, selectingModel=false, modelError='', visibleModels=[], activeModel=-1;
  const menu=$('model-menu'),picker=$('model-picker'),search=$('model-search');
  function closeModels(focus=false){
    if(menu.hidden)return;
    menu.hidden=true;$('model').setAttribute('aria-expanded','false');search.removeAttribute('aria-activedescendant');
    vscode.postMessage({type:'model-menu-closed'});if(focus)$('model').focus();
  }
  function openModels(){
    menu.hidden=false;$('model').setAttribute('aria-expanded','true');search.focus();
  }
  function activateModel(index){
    activeModel=index;
    for(const [i,option] of Array.from($('model-options').querySelectorAll('[role="option"]')).entries()){
      option.classList.toggle('active',i===index);
      if(i===index){search.setAttribute('aria-activedescendant',option.id);option.scrollIntoView({block:'nearest'});}
    }
    if(index<0)search.removeAttribute('aria-activedescendant');
  }
  function selectModel(model){
    if(busy||selectingModel)return;
    selectingModel=true;modelError='';renderModels();vscode.postMessage({type:'select-model',id:model.id});
  }
  function renderModels(){
    const query=search.value.trim().toLowerCase();
    visibleModels=catalog.filter(m=>(m.name+' '+m.id).toLowerCase().includes(query));
    const options=$('model-options');options.replaceChildren();let group;
    for(const [index,model] of visibleModels.entries()){
      const section=model.frontier?'Frontier picks':'All other models';
      if(section!==group){text('div',section,options).className='model-group';group=section;}
      const option=document.createElement('button');option.type='button';option.className='model-option';option.id='model-option-'+index;
      option.setAttribute('role','option');option.setAttribute('aria-selected',String(model.id===modelId));option.tabIndex=-1;option.disabled=busy||selectingModel;
      const info=document.createElement('span');info.className='model-info';text('strong',model.name,info);text('span',model.id,info).className='model-id';
      const detail=[model.tools===true?'Tools':model.tools===false?'No tools advertised':'Tool support unknown',model.context?model.context.toLocaleString()+' context':''].filter(Boolean).join(' · ');
      text('small',detail,info);option.append(info);text('span',model.id===modelId?'✓':'',option).className='model-check';
      option.onclick=()=>selectModel(model);option.onmouseenter=()=>activateModel(index);options.append(option);
    }
    $('model-count').textContent=visibleModels.length+' of '+catalog.length+' models';
    const feedback=$('model-feedback');feedback.hidden=!(modelError||loadingModels||selectingModel||!visibleModels.length);
    feedback.textContent=modelError|| (selectingModel?'Selecting model…':loadingModels?'Loading models…':query?'No matching models.':'No models loaded. Refresh to retry.');
    feedback.classList.toggle('error',!!modelError);feedback.setAttribute('role',modelError?'alert':'status');
    $('model-refresh').disabled=busy||loadingModels||selectingModel;
    activateModel(-1);
  }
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
    if(e.type==='model-catalog'){
      catalog=e.models||[];loadingModels=!!e.loading;modelError=e.error||'';selectingModel=false;modelId=e.selected||modelId;
      $('model-label').textContent=catalog.find(m=>m.id===modelId)?.name||(modelId?modelId.split('/').pop():'Choose model');
      renderModels();if(e.open&&!busy)openModels();return;
    }
    if(e.type==='model-selected'){modelId=e.id;selectingModel=false;closeModels(true);return;}
    if(e.type==='assistant_text_delta'){
      if(!assistant)assistant=bubble('assistant','').querySelector('pre');
      assistant.textContent+=e.text;scroll();return;
    }
    if(e.type==='user'){bubble('user',e.text);return;}
    if(e.type==='error'){if(!menu.hidden&&(loadingModels||selectingModel)){modelError=e.message;loadingModels=false;selectingModel=false;renderModels();return;}if(needsKey){let error=$('connection-error');if(!error){error=text('p','',$('connection'));error.id='connection-error';error.className='error';error.setAttribute('role','alert');}error.textContent=e.message;}else bubble('error',e.message);return;}
    if(e.type==='notice'){assistant=undefined;text('p',e.text,list).className='notice';scroll();return;}
    if(e.type==='tool_use'){
      hasContent=true;surfaces();assistant=undefined;const card=document.createElement('details');card.dataset.call=e.tool_use_id;
      text('summary',e.tool_name.replace(/^mcp__pretender__/,'')+' · running',card);
      text('pre',JSON.stringify(e.args,null,2),card);list.append(card);scroll();return;
    }
    if(e.type==='tool_result'){
      const card=Array.from(list.querySelectorAll('details')).reverse().find(c=>c.dataset.call===e.tool_use_id);
      if(card){card.querySelector('summary').textContent=e.tool_name.replace(/^mcp__pretender__/,'')+(e.is_error?' · failed':' · done');text('pre',e.content,card);card.classList.toggle('error',!!e.is_error);
        if(e.tool_name==='mcp__mplab__mplab_build_project'){
          try{const result=JSON.parse(e.content);for(const d of (result.diagnostics||[]).slice(0,100)){
            if(typeof d.path!=='string'||!Number.isInteger(d.line)||d.line<1)continue;
            const button=text('button',d.path.split(/[\\/]/).pop()+':'+d.line+' '+String(d.message||''),card);
            button.type='button';button.title=d.path;button.onclick=()=>vscode.postMessage({type:'open-diagnostic',path:d.path,line:d.line});
          }}catch{/* Other provider results stay plain text. */}
        }
      }scroll();return;
    }
    if(e.type==='permission'){
      assistant=undefined;const box=document.createElement('section');box.className='permission';text('strong','Allow '+e.name+'?',box);text('pre',JSON.stringify(e.args,null,2),box);
      for(const [label,allow] of [['Allow',true],['Deny',false]]){const b=text('button',label,box);b.onclick=()=>{vscode.postMessage({type:'permission',id:e.id,allow});box.remove();};}list.append(box);scroll();return;
    }
    if(e.type==='reset'){list.replaceChildren();assistant=undefined;hasContent=false;surfaces();return;}
    if(e.type==='snapshot'){list.replaceChildren();assistant=undefined;hasContent=false;for(const event of e.events)render(event);surfaces();return;}
    if(e.type==='status'){
      busy=e.busy;needsKey=!!e.needsKey;surfaces();$('send').disabled=busy||needsKey||!e.model||!e.trusted;$('stop').hidden=!busy;$('new').disabled=busy;$('configure').disabled=busy;$('model').disabled=busy;$('connect').disabled=busy;
      modelId=e.model||'';$('model-label').textContent=catalog.find(m=>m.id===modelId)?.name||(modelId?modelId.split('/').pop():'Choose model');$('model').title=e.model||'Choose model';
      if(busy)closeModels();else if(!menu.hidden)renderModels();
      $('status').textContent=!e.trusted?'Project trust required':busy?'Working…':e.model?'Ready':'Choose a model';
      if(!busy){for(const box of list.querySelectorAll('.permission'))box.remove();for(const card of list.querySelectorAll('details')){const s=card.querySelector('summary');if(s.textContent.endsWith(' · running'))s.textContent=s.textContent.replace(/ · running$/,' · interrupted');}}
    }
  }
  $('send').onclick=()=>{const value=$('prompt').value.trim();if(!value||busy)return;vscode.postMessage({type:'send',text:value,allowChanges:$('allow').checked});$('prompt').value='';$('allow').checked=false;};
  $('prompt').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();$('send').click();}};
  $('model').onclick=()=>{
    if(!menu.hidden){closeModels();return;}
    modelError='';loadingModels=true;search.value='';renderModels();openModels();vscode.postMessage({type:'model'});
  };
  $('model-refresh').onclick=()=>{modelError='';loadingModels=true;renderModels();vscode.postMessage({type:'model',refresh:true});};
  $('model').onkeydown=e=>{if(e.key==='ArrowDown'){e.preventDefault();if(menu.hidden)$('model').click();else search.focus();}};
  search.oninput=renderModels;
  menu.onkeydown=e=>{
    if(e.key==='Escape'){e.preventDefault();e.stopPropagation();closeModels(true);}
    else if(e.key==='ArrowDown'||e.key==='ArrowUp'){
      e.preventDefault();if(!visibleModels.length)return;search.focus();
      activateModel(e.key==='ArrowDown'?(activeModel+1)%visibleModels.length:(activeModel<0?visibleModels.length-1:(activeModel-1+visibleModels.length)%visibleModels.length));
    }else if(e.key==='Enter'&&e.target===search&&activeModel>=0){e.preventDefault();selectModel(visibleModels[activeModel]);}
  };
  document.addEventListener('pointerdown',e=>{if(!picker.contains(e.target))closeModels();});
  document.addEventListener('focusin',e=>{if(!picker.contains(e.target))closeModels();});
  for(const id of ['configure','new','stop','connect','other-provider'])$(id).onclick=()=>vscode.postMessage({type:id});
  for(const button of document.querySelectorAll('[data-prompt]'))button.onclick=()=>{$('prompt').value=button.dataset.prompt;$('prompt').focus();};
  $('open').onchange=()=>{if($('open').value)vscode.postMessage({type:'open',view:$('open').value,beside:true});$('open').value='';};
  window.addEventListener('message',e=>render(e.data));vscode.postMessage({type:'ready'});
})();
