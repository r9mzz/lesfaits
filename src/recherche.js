(async function () {
  const page = document.currentScript.closest('main');
  const get = id => page.querySelector('#' + id);
  const input = get('search-input');
  const category = get('search-category');
  const day = get('search-date');
  const sort = get('sort-select');
  const count = get('search-count');
  const results = get('search-results');
  const params = new URLSearchParams(location.search);
  const labels = {societe:'Société', science:'Science', economie:'Économie', tech:'Technologie', sante:'Santé', environnement:'Environnement'};
  const months = 'janvier février mars avril mai juin juillet août septembre octobre novembre décembre'.split(' ');
  const normalize = value => String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  input.value = params.get('q') || '';
  day.value = params.get('date') || '';
  if (['recent','ancien'].includes(params.get('tri'))) sort.value = params.get('tri');

  function publicationKey(article) {
    // L'index historique conserve la date française affichée au lecteur.
    const match = /^(\d{1,2})\s+(\S+)\s+(\d{4})(?:,?\s+(\d{1,2})h(\d{2}))?/u.exec(article.date || '');
    if (!match) return article.date_iso || '';
    const month = months.indexOf(match[2].toLowerCase()) + 1;
    if (!month) return article.date_iso || '';
    const pad = x => String(x || 0).padStart(2, '0');
    return match[3] + '-' + pad(month) + '-' + pad(match[1]) + 'T' + pad(match[4]) + ':' + pad(match[5]);
  }

  function element(tag, cls, text) {
    const node = document.createElement(tag);
    node.className = cls;
    node.textContent = text || '';
    return node;
  }

  function highlighted(node, text, query) {
    if (!query) { node.textContent = text; return; }
    const term = query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    for (const [i, part] of text.split(new RegExp('(' + term + ')', 'gi')).entries()) {
      node.append(i % 2 ? element('mark', 'search-mark', part) : part);
    }
  }

  function card(article, query) {
    const link = element('a', 'search-result');
    link.href = '/articles/' + encodeURIComponent(article.slug) + '.html';
    const img = element('img', 'search-result__img');
    img.src = '/assets/images/' + encodeURIComponent(article.slug.normalize('NFD').replace(/[\u0300-\u036f]/g, '')) + '-480.webp';
    img.alt = '';
    img.loading = 'lazy';
    const body = element('div', 'search-result__body');
    const title = element('div', 'search-result__titre');
    highlighted(title, article.titre, query);
    body.append(element('div', 'search-result__cat', labels[article.categorie] || article.categorie), title);
    if (article.excerpt) {
      const excerpt = element('div', 'search-result__excerpt');
      highlighted(excerpt, article.excerpt.length > 150 ? article.excerpt.slice(0, 150) + '…' : article.excerpt, query);
      body.append(excerpt);
    }
    body.append(element('div', 'search-result__meta', article.date));
    link.append(img, body);
    return link;
  }

  let articles;
  try {
    const response = await fetch('/data/search.json', {signal: AbortSignal.timeout(10000)});
    if (!response.ok) throw Error();
    articles = await response.json();
    if (!Array.isArray(articles)) throw Error();
  } catch {
    results.textContent = 'Impossible de charger les articles. Actualisez la page pour réessayer.';
    return;
  }
  if (!page.isConnected) return;
  for (const key of new Set(articles.map(a => a.categorie).filter(Boolean).sort())) {
    category.add(new Option(labels[key] || key, key));
  }
  category.value = params.get('rubrique') || '';

  function render(syncUrl) {
    const query = input.value.trim();
    const term = normalize(query);
    if (syncUrl) {
      const url = new URL(location.href);
      for (const [key, value] of Object.entries({q:query, rubrique:category.value, date:day.value, tri:sort.value === 'pertinence' ? '' : sort.value})) {
        if (value) url.searchParams.set(key, value);
        else url.searchParams.delete(key);
      }
      history.replaceState(history.state, '', url);
    }
    results.replaceChildren();
    if (term.length < 2 && !category.value && !day.value) {
      count.textContent = 'Saisissez au moins deux caractères ou choisissez un filtre.';
      return;
    }
    const matches = articles.filter(a =>
      (!category.value || a.categorie === category.value) &&
      (!day.value || publicationKey(a).slice(0, 10) === day.value) &&
      [a.titre, a.excerpt, labels[a.categorie] || a.categorie].some(value => normalize(value).includes(term))
    );
    if (sort.value !== 'pertinence') {
      const direction = sort.value === 'recent' ? -1 : 1;
      matches.sort((a, b) => direction * publicationKey(a).localeCompare(publicationKey(b)));
    }
    count.textContent = matches.length ? matches.length + (matches.length > 1 ? ' articles' : ' article') : 'Aucun résultat. Essayez un autre mot ou ajustez les filtres.';
    results.replaceChildren(...matches.map(a => card(a, query)));
  }
  input.addEventListener('input', () => render(true));
  for (const control of [day, category, sort]) control.addEventListener('change', () => render(true));
  render(false);
})();
