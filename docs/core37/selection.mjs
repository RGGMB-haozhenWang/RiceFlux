const visibleLimit = 80;

export function selectItems({title, items, selected, apply}) {
  const dialog = document.createElement('dialog');
  dialog.className = 'filter-picker';
  const heading = document.createElement('h2');
  heading.textContent = title;
  dialog.setAttribute('aria-label', title);
  const query = document.createElement('input');
  query.type = 'search';
  query.placeholder = '按名称、编号或分类搜索';
  query.setAttribute('aria-label', '搜索' + title);
  const status = document.createElement('p');
  status.className = 'note';
  status.setAttribute('role', 'status');
  const list = document.createElement('div');
  list.className = 'filter-options';
  const actions = document.createElement('div');
  actions.className = 'filter-picker-actions';
  const pending = new Set(selected);
  const matchText = value => value.normalize('NFKC').trim().toLowerCase();

  function render() {
    const terms = matchText(query.value).split(/\s+/).filter(Boolean);
    const matches = items.filter(item => terms.every(term => matchText(item.search || item.label).includes(term)));
    // Keep picked items at the top so they can be removed without retyping a search.
    const visible = matches.filter(item => pending.has(item.id)).concat(matches.filter(item => !pending.has(item.id)));
    status.textContent = '已选 ' + pending.size + ' 项 · 匹配 ' + matches.length +
      (matches.length > visibleLimit ? ' 项 · 显示前 ' + visibleLimit + ' 项' : ' 项');
    list.replaceChildren(...visible.slice(0, visibleLimit).map(item => {
      const label = document.createElement('label');
      const check = document.createElement('input');
      check.type = 'checkbox';
      check.checked = pending.has(item.id);
      const text = document.createElement('span');
      text.textContent = item.label;
      check.onchange = () => {
        if (check.checked) pending.add(item.id);
        else pending.delete(item.id);
        status.textContent = '已选 ' + pending.size + ' 项 · 匹配 ' + matches.length + ' 项';
      };
      label.append(check, text);
      return label;
    }));
  }

  function button(label, action) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.onclick = action;
    return button;
  }
  actions.append(button('清空选择', () => { pending.clear(); render(); }),
    button('取消', () => dialog.close()),
    button('应用筛选', () => { apply(pending); dialog.close(); }));
  query.oninput = render;
  dialog.addEventListener('close', () => dialog.remove(), {once: true});
  dialog.append(heading, query, status, list, actions);
  document.body.append(dialog);
  render();
  dialog.showModal();
  query.focus();
}
