"use strict";

// Keep the action visible below the title, including in the narrow project drawer.
function projectAssignment(row){
  const explanations = {
    standalone:"在项目外创建",
    multiple:"工作区不唯一",
    missing:"缺少工作区记录",
    manual:"已手动归属"
  };
  if (!Object.hasOwn(explanations,row.assignment)) return "";
  const manual = row.assignment==="manual";
  return `<div class="assignment">
    <span>${explanations[row.assignment]}</span>
    <button type="button" data-assign-session="${esc(JSON.stringify([row.source,row.session]))}"
      aria-haspopup="dialog">${manual?"更改归属":"指定项目"}</button></div>`;
}

document.addEventListener("click", async event=>{
  const opener=event.target.closest("button[data-assign-session]");
  if (!opener || document.getElementById("assign-project")) return;
  const [source,session]=JSON.parse(opener.dataset.assignSession);
  const row=list(state.data?.sessions).find(r=>r.source===source && r.session===session && r.assignment);
  if (!row) return toast("会话已更新，请重新打开项目");
  const manual=row.assignment==="manual";
  const fromDrawer=$("drawer-body").contains(opener);
  const dialog=document.createElement("dialog");
  dialog.id="assign-project";
  dialog.setAttribute("aria-labelledby","assign-heading");
  dialog.innerHTML=`<form>
      <h2 id="assign-heading">${manual?"更改项目归属":"指定项目"}</h2>
      <p class="assignment-title">${esc(row.summary || source+"会话")}</p>
      <label for="project-name">项目名称或路径</label>
      <input id="project-name" list="project-options" autocomplete="off" required maxlength="1024"
        placeholder="选择已有项目或输入名称" value="${esc(manual?row.project:"")}" autofocus>
      <datalist id="project-options"></datalist>
      <p>对该会话所有日期生效，仅更新本地账本。</p>
      <p role="alert" hidden></p>
      <div class="assignment-actions">
        ${manual?'<button type="button" data-undo>撤销归属</button>':""}
        <button type="button" data-cancel>取消</button>
        <button type="submit">保存</button>
      </div>
    </form>`;
  document.body.appendChild(dialog);
  dialog.addEventListener("close",()=>dialog.remove(),{once:true});
  dialog.querySelector("[data-cancel]").onclick=()=>dialog.close();
  const input=dialog.querySelector("input");
  const alert=dialog.querySelector("[role=alert]");
  const warn=message=>{alert.textContent=message;alert.hidden=false;};
  let busy=false;
  dialog.addEventListener("cancel",e=>{if (busy) e.preventDefault();});
  async function save(undo){
    if (busy) return;
    const project=undo?"":input.value.trim();
    if (!undo && (!project || ["未归属项目","独立会话"].includes(project))){
      warn("请填写项目名称或路径");
      input.focus();
      return;
    }
    busy=true;
    for (const b of dialog.querySelectorAll("button,input")) b.disabled=true;
    try {
      const result=await get("/api/projects/assign",{method:"POST",
        headers:{"Content-Type":"application/json","X-Infinite-Token":"1"},
        body:JSON.stringify({source,session,project})});
      dialog.close();
      await load();
      const message=undo?"已撤销手动归属":"已移至"+result.project;
      if (fromDrawer && $("drawer").open && drawPagedBody){
        const body=$("drawer-body"),scroll=body.scrollTop;
        body.innerHTML=drawPagedBody();
        if (body.querySelector(".assignment") || list(state.data.sessions).some(r=>r.project===row.project)){
          const notice=document.createElement("p");
          notice.className="assignment-updated";notice.setAttribute("role","status");
          notice.textContent=message;
          body.prepend(notice);
          body.scrollTop=scroll;
          return;
        }
        $("drawer").close();
      }
      toast(message);
    }catch{
      busy=false;
      for (const b of dialog.querySelectorAll("button,input")) b.disabled=false;
      warn("未能更改归属，请刷新账本后重试");
    }
  }
  dialog.querySelector("form").onsubmit=e=>{e.preventDefault();save(false);};
  const undo=dialog.querySelector("[data-undo]");
  if (undo) undo.onclick=()=>save(true);
  dialog.showModal();
  input.select();
  let projects=list(state.data.projects).map(p=>p.project);
  try { projects=(await get("/api/projects")).projects; } catch { /* Today's list is sufficient offline. */ }
  const choices=dialog.querySelector("datalist");
  for (const name of projects){
    if (!name || ["未归属项目","独立会话"].includes(name)) continue;
    const option=document.createElement("option");option.value=name;choices.appendChild(option);
  }
});
