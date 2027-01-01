"""Pose la barre et le pied de page de la une v3 sur toutes les pages du site.
Idempotent : relançable après chaque rebuild ou génération d'article."""
import hashlib, html, json, re, sys, pathlib
from datetime import date
RACINE = pathlib.Path(__file__).resolve().parent.parent if '__file__' in globals() else pathlib.Path('.').resolve()
LOGO = '<svg class="brand__icon" width="28" height="28" viewBox="0 0 200 200" aria-hidden="true" focusable="false"><rect width="200" height="200" rx="28" fill="#141416"/><circle cx="100" cy="100" r="72" fill="none" stroke="#6C85BD" stroke-width="4"/><circle cx="28" cy="100" r="7" fill="#6C85BD"/><circle cx="172" cy="100" r="7" fill="#6C85BD"/><text x="84" y="132" font-family="Georgia,\'Times New Roman\',serif" font-size="92" font-weight="700" fill="#F1EFE8" text-anchor="middle">l</text><text x="128" y="132" font-family="Georgia,\'Times New Roman\',serif" font-size="92" font-weight="700" fill="#6C85BD" text-anchor="middle">f</text></svg>'
RUB = [("breves","Brèves"),("categories/societe","Société"),("categories/science","Science"),("categories/economie","Économie"),("categories/tech","Tech"),("categories/sante","Santé"),("categories/environnement","Environnement")]
SOC = [("https://www.instagram.com/lesfaits.info/","Instagram"),("https://vm.tiktok.com/ZNREEtbKk/","TikTok"),("https://x.com/Lesfaitsinfo","X"),("https://www.linkedin.com/in/lesfaits-info-37b377420/","LinkedIn")]
L = lambda h,t: f'<a href="/{h}.html">{t}</a>'
S = lambda h,t: f'<a href="{h}" target="_blank" rel="noopener">{t}</a>'
JS = r"""(function(){var $=function(i){return document.getElementById(i)},C={societe:"Société",science:"Science",economie:"Économie",tech:"Tech",sante:"Santé",environnement:"Environnement"},D=null;
/* Menu et recherche : deux petits panneaux accrochés à la barre, qui ne bouge pas (01/01). */
function ouvert(){return document.querySelector(".pg3-pn.o")}
function ferme(){var o=ouvert();if(o)o.classList.remove("o");["pg3b","pg3c","pg3s"].forEach(function(i){$(i).setAttribute("aria-expanded","false")})}
function ouvre(i,b,e){var o=$(i),d=o.classList.contains("o");ferme();if(d)return;
if(i==="pg3m"&&$("pg3c").offsetWidth){var c=$("pg3c").getBoundingClientRect();o.style.left=c.left-o.parentNode.getBoundingClientRect().left-6+"px"}else o.style.left="";
o.classList.add("o");b.setAttribute("aria-expanded","true");
/* ouvert au clavier : on entre tout de suite dans la liste */
if(e&&!e.detail)[].some.call(o.querySelectorAll("a"),function(a){return a.offsetWidth&&(a.focus(),1)})}
function data(cb){if(D)return cb(D);fetch("/data/articles.json").then(function(r){return r.json()}).then(function(d){D=(Array.isArray(d)?d:d.articles||[]);cb(D)})}
window.pg3Carte=function(a){var c=C[a.categorie]||"",e=function(s){return String(s||"").replace(/&/g,"&amp;").replace(/</g,"&lt;")};return '<a class="f-c r--'+a.categorie+'" href="/articles/'+a.slug+'.html"><span class="f-im"><img loading="lazy" src="/assets/images/'+a.slug+'-480.webp" alt="" onerror="this.remove()"></span><span class="f-tx"><span class="f-m"><b>'+c+'</b> · '+(a.nb_sources?a.nb_sources+' sources':(a.date||"").split(",")[0])+'</span><h3>'+e(a.titre)+'</h3></span></a>'};
window.pg3Data=data;
["pg3b","pg3c"].forEach(function(i){$(i).onclick=function(e){e.preventDefault();ouvre("pg3m",this,e)}});
document.addEventListener("click",function(e){if(ouvert()&&!e.target.closest(".pg3-pn,#pg3b,#pg3c,#pg3s"))ferme()});
var large=innerWidth;addEventListener("resize",function(){if(innerWidth!==large){large=innerWidth;ferme()}});
$("pg3a").onclick=function(e){if(history.length>1&&document.referrer.indexOf(location.origin+"/")===0){e.preventDefault();history.back()}};
$("pg3s").onclick=function(){ouvre("pg3r",this);data(function(){});$("pg3q").focus()};
$("pg3q").onkeydown=function(e){if(e.key!=="Enter")return;if(matchMedia("(pointer:coarse)").matches)return this.blur();var a=$("pg3qr").querySelector("a");if(a)a.click()};
$("pg3x").onclick=ferme;document.addEventListener("keydown",function(e){var o=ouvert();if(e.key!=="Escape"||!o)return;ferme();(o.id==="pg3r"?$("pg3s"):$("pg3c").offsetWidth?$("pg3c"):$("pg3b")).focus()});
/* Mot par mot, au début des mots : « trump iran » trouve, « ia » ne trouve plus « confiance », « voeux » vaut « vœux ». */
var n=function(t){return " "+(t||"").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g,"").replace(/œ/g,"oe").replace(/æ/g,"ae").replace(/[^a-z0-9]+/g," ").trim()},
tous=function(t,q){t=n(t);return q.split(" ").every(function(m){return t.indexOf(" "+m)>=0})},
reste=function(){var r=$("pg3qr");r.classList.toggle("reste",r.scrollHeight-r.scrollTop-r.clientHeight>8)};
$("pg3qr").onscroll=reste;
/* Rien tant qu'on n'a rien écrit, puis la photo et le titre (01/01). */
$("pg3q").oninput=function(){var q=n(this.value).trim(),c=$("pg3r").classList;if(q.length<2){c.remove("r");return}data(function(d){if(n($("pg3q").value).trim()!==q)return;
var r=d.filter(function(a){return tous(a.titre+" "+[].concat(a.resume||[]).join(" ")+" "+(C[a.categorie]||""),q)}),z=function(a){return !tous(a.titre,q)},e=function(s){return String(s||"").replace(/&/g,"&amp;").replace(/</g,"&lt;")};
r=r.filter(function(a){return !z(a)}).concat(r.filter(z));$("pg3qn").textContent=r.length?"":"Rien trouvé. Essayez un autre mot.";
$("pg3qr").innerHTML=r.slice(0,20).map(function(a){return '<a href="/articles/'+a.slug+'.html"><span class="pg3-im"><img loading="lazy" decoding="async" src="/assets/images/'+a.slug+'-480.webp" alt="" onerror="this.remove()"></span><span>'+e(a.titre)+'<small><b class="r--'+a.categorie+'">'+(C[a.categorie]||"")+'</b> · '+e((a.date||"").split(",")[0].replace(/^1 /,"1er "))+'</small></span></a>'}).join("");$("pg3qr").scrollTop=0;c.add("r");reste()})};
document.querySelectorAll(".pg3-nav a:not([id]),.pg3-me a").forEach(function(a){if(a.pathname===location.pathname&&!a.hash)a.setAttribute("aria-current","page")});
/* La photo touchée va à sa place dans la brève, et y revient au retour (01/01, avec Sablio). La page est
   là et se clique dès la première image ; un navigateur qui ne sait pas faire l'ouvre comme avant.
   Un téléphone trop lent à le préparer (plus de 70 ms) ne le refait plus de la visite. */
var memo={};try{memo=sessionStorage;memo.vole=memo.vole||""}catch(x){memo={}}
if(memo.lent)document.head.appendChild(document.createElement("style")).textContent="@view-transition{navigation:none}";
var vue=function(m){var b=m&&m.getBoundingClientRect();return b&&b.width&&b.bottom>0&&b.top<innerHeight&&b.right>0&&b.left<innerWidth?m:null},
tete=function(){return vue(document.querySelector(".art__hero"))},
photo=function(u){var l=document.querySelectorAll('a[href$="'+u+'"]'),i,m;if(u.indexOf("/articles/"))return null;for(i=0;i<l.length;i++)if(m=vue(l[i].querySelector("img:not(.halo)")))return m;return null},
vole=function(t,m){if(!m)return t.skipTransition();var r=document.documentElement.classList;m.classList.add("vole");r.toggle("revient",!m.matches(".art__hero"));var f=function(){m.classList.remove("vole");r.remove("revient")};t.finished.then(f,f)},
chemin=function(e){return new URL(e.url).pathname};
addEventListener("pageswap",function(e){var t=e.viewTransition,a=e.activation;if(!t)return;if(!a||!a.entry)return t.skipTransition();
var c=photo(chemin(a.entry));memo.vole=c?chemin(a.entry)+" "+c.currentSrc:"";vole(t,a.navigationType==="traverse"?tete()||c:c||tete())});
addEventListener("pagereveal",function(e){var t=e.viewTransition,a=window.navigation&&navigation.activation,h=document.querySelector(".art__hero"),v=(memo.vole||"").split(" "),d=performance.now();
/* la petite photo, déjà chargée, attend derrière la grande : pas de trou gris à l'ouverture */
if(h&&!h.complete&&v[0]===location.pathname&&v[1])h.style.background='url("'+v[1]+'") center/cover';
if(!t)return;t.ready.then(function(){if(performance.now()-d>70)memo.lent=1}).catch(function(){});if(!a||!a.from)return t.skipTransition();
var c=photo(chemin(a.from));vole(t,a.navigationType==="traverse"?c||tete():tete()||c)});
/* Safari et Firefox : la page visée est chargée dès qu'on pose le doigt (26/12). */
if(!(HTMLScriptElement.supports&&HTMLScriptElement.supports("speculationrules"))){var vus={};["touchstart","mouseover"].forEach(function(e){document.addEventListener(e,function(v){var a=v.target.closest&&v.target.closest("a[href]");if(!a||a.origin!==location.origin||a.hash||a.target||!/(\/|\.html)$/.test(a.pathname)||vus[a.href])return;vus[a.href]=1;fetch(a.href).catch(function(){})},{passive:true})})}
})();"""
def _svg(d, trait=2):
    return ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" '
            f'stroke-width="{trait}" aria-hidden="true">{d}</svg>')
# Six rubriques, même taille et même force : aucune n'est mise en avant. Des mots, pas
# d'icônes (28/12 : « ça fait trop IA avec les logos ») ni de photos (01/01 : « dégueulasse »).
def tuiles():
    return ('<nav class="tuiles" aria-label="Rubriques">'
            + "".join(f'<a class="rub r--{h.split("/")[-1]}" href="/{h}.html">{n}</a>' for h, n in RUB[1:])
            + '</nav>')
_MARQUE = '<a href="/" class="pg3-brand">'+LOGO+'<span><b>les</b>faits</span></a>'
_LOUPE = _svg('<circle cx="11" cy="11" r="7"/><path d="m20 20-3.8-3.8"/>')
BARRE = ('<!--pg3-barre--><div class="pg3-bar"><div class="pg3-in"><a href="/breves.html" class="pg3-ret" id="pg3a" aria-label="Retour">'+_svg('<path d="M19 12H5m6-6-6 6 6 6"/>')+'</a>'+_MARQUE
  +'<nav class="pg3-nav" aria-label="Le journal">'+L("breves","Brèves")+'<a href="/breves.html" id="pg3c" role="button" aria-expanded="false" aria-controls="pg3m">Rubriques</a>'+L("methode","Méthode")+'</nav>'
  '<span class="pg3-r"><button class="pg3-t" id="pg3s" aria-label="Chercher un sujet" aria-expanded="false" aria-controls="pg3r">'+_LOUPE+'Chercher un sujet</button>'
  '<button class="pg3-t" id="pg3b" aria-label="Menu" aria-expanded="false" aria-controls="pg3m">'+_svg('<path d="M4 9h16"/><path d="M4 15h16"/>')+'</button></span>'
  # Les pages du journal ne sont dans le menu que sur téléphone, où la barre n'a pas la place.
  '<div class="pg3-pn pg3-me" id="pg3m"><nav class="pg3-pages" aria-label="Pages du journal">'+L("breves","Brèves")+L("methode","Méthode")+'</nav>'+tuiles()+'</div>'
  '<div class="pg3-pn pg3-sr" id="pg3r"><label class="pg3-qb">'+_LOUPE+'<input id="pg3q" class="pg3-q" type="search" placeholder="Chercher un sujet" aria-label="Chercher un sujet" enterkeyhint="search" autocomplete="off"></label>'
  '<button class="pg3-t" id="pg3x" aria-label="Fermer">'+_svg('<path d="M7 7l10 10M17 7 7 17"/>', 1.7)+'</button>'
  '<div class="pg3-res"><p class="pg3-qn" id="pg3qn" role="status"></p><div id="pg3qr"></div></div></div></div></div>'
  '<script>'+JS+'</script><!--/pg3-barre-->')
PIED = ('<!--pg3-pied--><footer class="pg3-foot"><div class="pg3-in"><div class="pg3-fb"><a href="/" class="pg3-brand">'+LOGO+'<span><b>les</b>faits</span></a><p>Journal français rédigé par IA, vérifié en trois passes. Sans publicité, sans actionnaires, sans cookie de pistage.</p></div>'
  '<div><h4>Rubriques</h4>'+"".join(L(h,t) for h,t in RUB)+'</div>'
  '<div><h4>Le journal</h4>'+L("archive","Tous les articles")+L("favoris","Mes favoris")+L("methode","Notre méthode")+L("corrections","Corrections publiques")+L("a-propos","À propos")+'<a href="/feed.xml">Flux RSS</a><a href="/#newsletter">Newsletter</a></div>'
  '<div><h4>Réseaux</h4>'+"".join(S(h,t) for h,t in SOC)+'</div>'
  '<div><h4>Contact</h4>'+L("contact","Nous écrire")+'<a href="/contact.html#erreur">Signaler une erreur</a>'+L("mentions-legales","Mentions légales")+L("confidentialite","Confidentialité")+L("cgu","CGU")+'</div></div>'
  '<div class="pg3-in pg3-bas"><span>© Les Faits · CC BY-NC-ND 4.0</span><span>Protocole éditorial v1.2</span></div></footer><!--/pg3-pied-->')

# ── Listes : Articles, Brèves et rubriques, un seul gabarit (26/12) ────────
# Les rubriques gardaient l'ancien titre, plus petit et décalé, et d'autres cartes.
# Articles et Brèves attendaient data/articles.json (200 Ko) avant d'afficher quoi que
# ce soit : les cartes sont maintenant écrites dans la page, le script ne fait que filtrer.
KIOSQUE = {
 "breves.html": ("Brèves", "L’essentiel d’une info, en une minute.", "breve"),
 "archive.html": ("Articles", "Nos articles longs, pour aller plus loin.", "article"),
}
_NOMS_RUB = {h.split("/")[-1]: n for h, n in RUB[1:]}
_ARTICLES = {}
def _articles():
    """data/articles.json, lu une fois par racine."""
    racine = RACINE_COURANTE[0]
    if racine not in _ARTICLES:
        f = racine / "data/articles.json"
        _ARTICLES[racine] = json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
    return _ARTICLES[racine]

def soude(t):
    """Espaces insécables : ni « seul en fin de ligne, ni « 7 » et « 000 » séparés."""
    t = re.sub(r'« (?=\S)', '«\u00a0', t)
    return re.sub(r'(?<=\S) »', '\u00a0»', re.sub(r'(?<=\d) (?=\d{3}(?!\d))', '\u00a0', t))

def _chapeau(a):
    r = a.get("resume") or []
    try: r = json.loads(r) if isinstance(r, str) else r
    except ValueError: r = [r]
    return soude(" ".join(r if isinstance(r, list) else [str(r)]).strip())

def carte(a, vite=False, grand=False, date_vue=False):
    """La carte de `pg3Carte` (JS ci-dessus, qui sert encore à la recherche), écrite d'avance.
    Grande photo, titre court, couleur de la rubrique (27/12 : « petites images, grand texte »)."""
    e, c, s = html.escape, a.get("categorie") or "societe", html.escape(a["slug"])
    n = a.get("nb_sources")
    infos = ([f"{n} sources"] if n else []) + (["Article"] if a.get("format") != "breve" else [])
    return (f'<a class="f-c{" f-1" if grand else ""} r--{e(c)}" data-c="{e(c)}" href="/articles/{s}.html"><span class="f-im">'
            f'<img {"fetchpriority=" + chr(34) + "high" + chr(34) if vite else "loading=" + chr(34) + "lazy" + chr(34)} decoding="async" src="/assets/images/{s}-480.webp" '
            f'srcset="/assets/images/{s}-480.webp 480w, /assets/images/{s}.webp 1200w" sizes="(max-width:640px) 92vw, {"800px" if grand else TAILLE_CARTE}" alt="" onerror="this.remove()"></span>'
            f'<span class="f-tx"><span class="f-m"><b>{_NOMS_RUB.get(c, "Société")}</b>{" · " + _nom_jour(jour_de(a)).split(" ", 1)[1] if date_vue and jour_de(a) else ""}{"".join(" · " + i for i in infos)}</span>'
            f'<h3>{e(soude(str(a.get("titre") or "")), quote=False)}</h3>{"<p>" + e(_chapeau(a), quote=False) + "</p>" if grand else ""}</span></a>')

_JOURS = ("Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche")
_MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre")
def jour_de(a):
    """La date de parution, ou None si elle est illisible."""
    m = re.match(r"(\d{1,2})(?:er)? (\S+) (\d{4})", a.get("date") or "")
    return date(int(m[3]), _MOIS.index(m[2]) + 1, int(m[1])) if m and m[2] in _MOIS else None

def _nom_jour(d):
    return f"{_JOURS[d.weekday()]} {d.day}{'er' if d.day == 1 else ''} {_MOIS[d.month - 1]}"

def _groupes(articles, semaine=False):
    """Par jour pour les sept derniers jours de la liste, par mois avant."""
    jours = [j for j in map(jour_de, articles) if j]
    debut = max(jours).toordinal() - 6 if jours else 0
    groupes = {}
    for a in articles:
        j = jour_de(a)
        if j is None: cle = ("date-inconnue", "Sans date")
        elif j.toordinal() >= debut: cle = ("semaine", "Cette semaine") if semaine else (f"j-{j.isoformat()}", _nom_jour(j))
        else:
            memes = any(x.toordinal() >= debut and (x.year, x.month) == (j.year, j.month) for x in jours)
            cle = (f"m-{j.year}-{j.month:02d}", f"{'Plus tôt en ' + _MOIS[j.month - 1] if memes else _MOIS[j.month - 1].capitalize() + ' ' + str(j.year)}")
        groupes.setdefault(cle, []).append(a)
    return groupes

def _liste(titre, sous, filtres, articles, script="", semaine=False):
    premier = articles[0]["slug"] if articles else ""
    return ('<main class="f-page"><div class="pg3-in"><header class="f-tete"><h1>'+titre+'</h1><p>'+sous+'</p></header>'+filtres
      +"".join(f'<section class="f-g" id="{i}"><h2>{n}</h2><div class="f-grid{" f-r" + str(len(l) % 3) if i[:2] in ("j-", "se") and len(l) > 1 else ""}">'+"".join(carte(a, a["slug"] == premier, k == 0 and i[:2] in ("j-", "se"), semaine) for k, a in enumerate(l))+'</div></section>'
               for (i, n), l in _groupes(articles, semaine).items())
      +'</div>'+script+'\n</main>')

# `P` : avec <base href="/">, « ?cat=tech » seul donnait l'adresse de l'accueil, et un
# rechargement ou un retour arrière quittait la liste (26/12).
FILTRE = ('<script>(function(){var B=document.querySelectorAll("#k-f button"),P=location.pathname,cat=new URLSearchParams(location.search).get("cat")||"";'
      'function rendu(){document.querySelectorAll(".f-g").forEach(function(g){var n=0;g.querySelectorAll(".f-c").forEach(function(c){c.hidden=!!cat&&c.dataset.c!==cat;if(!c.hidden)n++});g.hidden=!n});'
      'B.forEach(function(b){var o=b.dataset.c===cat;b.classList.toggle("on",o);b.setAttribute("aria-pressed",o);'
      # téléphone : le filtre choisi reste à l'écran
      'if(o){var f=b.parentNode,p=b.offsetLeft-f.offsetLeft;if(p<f.scrollLeft||p+b.offsetWidth>f.scrollLeft+f.clientWidth-20)f.scrollLeft=p-40}})}'
      'B.forEach(function(b){b.onclick=function(){cat=b.dataset.c;history.replaceState(null,"",P+(cat?"?cat="+cat:""));rendu()}});if(cat)rendu()})();</script>')

def kiosque(titre, sous, mode):
    l = [a for a in _articles() if (a.get("format") == "breve") == (mode == "breve")]
    filtres = ('<div class="f-filtres" id="k-f"><button class="on" data-c="" aria-pressed="true">Tout</button>'
               + "".join(f'<button class="r--{c}" data-c="{c}" aria-pressed="false">{n}</button>' for c, n in _NOMS_RUB.items()) + '</div>')
    return _liste(titre, sous, filtres, l, FILTRE)

def rubrique(cat):
    """Même phrase pour les six : aucune rubrique n'est mise en avant."""
    l = [a for a in _articles() if a.get("categorie") == cat]
    filtres = ('<nav class="f-filtres" aria-label="Rubriques"><a href="/breves.html">Tout</a>'
               + "".join(f'<a class="r--{c}{" on" if c == cat else ""}" href="/categories/{c}.html"{" aria-current=page" if c == cat else ""}>{n}</a>'
                         for c, n in _NOMS_RUB.items()) + '</nav>'
               # téléphone : la rubrique ouverte est amenée à l'écran
               '<script>(function(){var n=document.querySelector(".f-filtres"),a=n.querySelector("[aria-current]").getBoundingClientRect();'
               'if(a.right>innerWidth-20)n.scrollLeft+=a.right-innerWidth+40})()</script>')
    return _liste(_NOMS_RUB[cat], "Du plus récent au plus ancien.", filtres, l, semaine=True)

# ── Vignette de partage et vitesse (26/12) ─────────────────────────────────
def partage(t, p):
    """Les pages sans photo à elles prennent la vignette du site (scripts/cartes_partage.py).
    Une brève sans photo prend le logo seul : l'autre image montre le titre de la dernière brève.
    « ?v= » change avec elle : les réseaux gardent en mémoire l'image d'une adresse déjà vue."""
    nom = "logo.jpg"
    if p.parent.name != "articles":
        a = (_articles() or [{}])[0]
        vu = f"{a.get('slug')}|{a.get('titre')}|{a.get('nb_sources')}"
        nom = "une.jpg?v=" + hashlib.sha1(vu.encode()).hexdigest()[:8]
    return re.sub(r'(<meta (?:property="og:image"|name="twitter:image") content=")https://lesfaits\.info/assets/(?:images/og-(?:home|default)|partage/\w+)\.jpg(?:\?v=\w+)?',
                  lambda m: m[1] + f"https://lesfaits.info/assets/partage/{nom}", t)

# Chrome télécharge la page visée dès qu'on pose le doigt ou qu'on s'attarde sur un
# lien ; les autres navigateurs passent par le petit relais à la fin de JS. « prefetch »
# et jamais « prerender » : la page serait exécutée d'avance, et le script d'Umami
# (lu le 26/12) compterait une visite pour chaque lien effleuré.
VITESSE = ('<!--vitesse--><link rel="preload" href="/src/fonts/schibsted.woff2" as="font" type="font/woff2" crossorigin/>'
  '<script type="speculationrules">{"prefetch":[{"where":{"and":[{"href_matches":"/*"},{"not":{"href_matches":"/*.xml"}},'
  '{"not":{"selector_matches":"a[href*=\'#\'],a[target],a[download]"}}]},"eagerness":"moderate"}]}</script><!--/vitesse-->')
def vitesse(t, adresse=""):
    t = re.sub(r'<!--vitesse-->.*?<!--/vitesse-->', '', t, flags=re.S)
    # La photo touchée vole jusqu'à celle de la brève : la page ne s'affiche qu'une fois cette
    # balise lue (pas l'image chargée), sinon le mouvement sautait deux fois sur cinq (01/01).
    # Adresse complète : ces pages ont un <base href="/">, « #photo » seul viserait l'accueil.
    t = re.sub(r'<img (?:id="photo" )?(?=[^>]*class="art__hero")', '<img id="photo" ', t, count=1)
    v = VITESSE.replace('<!--/vitesse-->', f'<link rel="expect" href="{adresse}#photo" blocking="render"/><!--/vitesse-->') if 'id="photo"' in t else VITESSE
    # Deux écritures de la même balise : 218 anciennes brèves étaient oubliées (vu le 01/01).
    return re.sub(r'<link (?=[^>]*rel="stylesheet")[^>]*href="/src/style\.css', lambda m: v + m[0], t, count=1)

def traiter(p):
    t = p.read_text(encoding="utf-8"); o = t
    t = re.sub(r'<!--pg3-barre-->.*?<!--/pg3-barre-->', '', t, flags=re.S)
    t = re.sub(r'<!--pg3-pied-->.*?<!--/pg3-pied-->', '', t, flags=re.S)
    if p.name in KIOSQUE and p.parent == RACINE_COURANTE[0]:
        t = re.sub(r'<main[\s>].*?\n</main>', lambda m: kiosque(*KIOSQUE[p.name]), t, count=1, flags=re.S)
    if p.parent.name == "categories" and p.stem in _NOMS_RUB and _articles():
        t = re.sub(r'<main[\s>].*?</main>', lambda m: rubrique(p.stem), t, count=1, flags=re.S)
    t = re.sub(r'<header class="header">.*?</header>', '', t, count=1, flags=re.S)
    t = re.sub(r'<div class="nav-overlay"[^>]*></div>', '', t)
    t = re.sub(r'<nav class="nav-mobile".*?</nav>', '', t, count=1, flags=re.S)
    t = re.sub(r'<footer[^>]*class="footer"[^>]*>.*?</footer>', PIED, t, count=1, flags=re.S)
    if PIED not in t: t = t.replace('</body>', PIED+'</body>', 1)
    t = re.sub(r'(<body[^>]*>)', lambda m: m.group(1)+BARRE, t, count=1)
    if 'class="' in re.search(r'<body[^>]*>', t).group(0):
        t = re.sub(r'<body([^>]*)class="(?![^"]*pg3)', r'<body\1class="pg3 ', t, count=1)
    else:
        t = t.replace('<body', '<body class="pg3"', 1)
    t = v4(t)
    t = pages_v4(t)
    t = breve(t, p.stem)
    if p.parent.name == "articles":
        t = article(t, p.stem)
    t = vitesse(partage(t, p), f"/{p.parent.name}/{p.name}")
    if t != o: p.write_text(t, encoding="utf-8")

def une(p):
    t = p.read_text(encoding="utf-8")
    t = re.sub(r'<!--pg3-ov-->.*?<!--/pg3-ov-->', '', t, flags=re.S)
    t = re.sub(r'<!--pg3-barre-->.*?<!--/pg3-barre-->', '', t, flags=re.S)
    # même barre que partout ; on garde cachés les éléments que le script de la une attend
    t = re.sub(r'<div class="a3-rub" id="rub">.*?</div></div>', '<div id="rub" hidden><span id="date"></span><button id="burger"></button></div>', t, count=1, flags=re.S)
    t = re.sub(r'(<body[^>]*>)', lambda m: m.group(1)+BARRE, t, count=1)
    # pied commun (15/12) : l'accueil v4 n'a plus de pied propre
    t = re.sub(r'<!--pg3-pied-->.*?<!--/pg3-pied-->', '', t, flags=re.S)
    t = t.replace('</body>', PIED+'</body>', 1)
    t = vitesse(partage(v4(t), p))
    p.write_text(t, encoding="utf-8")

# ── Format des brèves (23/12) ─────────────────────────────────────────────
# Une brève tient en 150 mots mais gardait la mise en page d'un long article.
# Le texte n'est pas touché : la photo passe en tête, le texte et les faits sont
# groupés, chaque renvoi porte le nom de sa source, et le bas de page mène à la
# brève suivante. Tout est ici, donc les brèves déjà publiées en profitent.
_BREVES = {}
def _breves_illustrees():
    """Brèves avec photo, de la plus récente à la plus ancienne (lu une fois par racine)."""
    racine = RACINE_COURANTE[0]
    if racine not in _BREVES:
        _BREVES[racine] = [a for a in _articles() if a.get("format") == "breve"
                           and (racine / f"assets/images/{a['slug']}-480.webp").exists()]
    return _BREVES[racine]

def _suite(slug, n=6):
    """Les brèves qui suivent celle-ci, puis on reprend au début : la lecture s'enchaîne."""
    l = _breves_illustrees()
    i = next((k for k, a in enumerate(l) if a["slug"] == slug), -1)
    suivantes = [a for a in l[i + 1:] + l[:max(i, 0)] if a["slug"] != slug][:n]
    if not suivantes:
        return None
    return _rail(suivantes)

def _rail(articles):
    return ('<div class="art__related"><div class="art__related-title">À suivre'
            '<a href="breves.html" class="art__related-more">Toutes les brèves →</a></div>'
            f'<div class="br-rail">{"".join(map(carte, articles))}</div></div>')

def _nom_court(nom, n=22):
    return nom if len(nom) <= n else nom[:n].rsplit(" ", 1)[0].rstrip(" ,-–—(") + "…"

def breve(t, slug):
    if 'class="art__format"' not in t:
        return t
    t = re.sub(r'<!--br--><div class="br-\w+">|</div><!--/br-->', '', t)
    fig = re.search(r'(?:<!-- Image source:[^>]*-->\s*)?<figure class="article__hero".*?</figure>\s*', t, re.S)
    if not fig or '<div class="art__share">' not in t or 'class="sources"' not in t:
        return t
    t = re.sub(r'(<body[^>]*class="pg3)(?! breve)', r'\1 breve', t, count=1)
    t = t.replace(fig.group(0), "", 1)
    t = re.sub(r'<div class="art">\s*', lambda m: '<div class="art">\n' + fig.group(0) + '<!--br--><div class="br-texte">', t, count=1)
    # les faits : le titre de section et ses paragraphes, sans la note de correction.
    # Hors de `br-texte` : sur ordinateur ils prennent toute la largeur sous la photo.
    t, n = re.subn(r'(<h2 class="art__h2".*?</h2>(?:\s*<p>.*?</p>)+)', r'</div><!--/br--><!--br--><div class="br-faits">\1</div><!--/br-->', t, count=1, flags=re.S)
    if not n:
        t = t.replace('<div class="art__share">', '</div><!--/br--><div class="art__share">', 1)
    # la note de correction vient juste après les faits : 74 brèves sur 124 en portent une,
    # et placée avant, elle repoussait l'information elle-même (27/12)
    notes = re.findall(r'<p class="art__correction"[^>]*>.*?</p>\s*', t[:t.find('<div class="art__share">')], re.S)
    if notes:
        for x in notes:
            t = t.replace(x, "", 1)
        t = re.sub(r'<div class="art__share">', lambda m: "".join(x.strip() + "\n" for x in notes) + m[0], t, count=1)
    # « 1 2 3 » → « LCP +2 » : le lecteur voit qui dit quoi sans descendre en bas
    noms = {n: html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
            for n, c in re.findall(r'<li id="source-(\d+)"[^>]*>\s*<cite>(.*?)</cite>', t, re.S)}
    def renvoi(m):
        s = re.sub(r' data-source="[^"]*"', '', m.group(0))
        nums = re.findall(r'href="#source-(\d+)"', s)
        if not nums or nums[0] not in noms:
            return s
        autres = len({noms.get(x, x) for x in nums} - {noms[nums[0]]})
        lib = _nom_court(noms[nums[0]]) + (f" +{autres}" if autres else "")
        return s.replace("<a ", f'<a data-source="{html.escape(lib)}" ', 1)
    t = re.sub(r'<sup class="cite-ref">.*?</sup>', renvoi, t, flags=re.S)
    # un nom se lit après le point, pas coincé avant lui
    t = re.sub(r'(<sup class="cite-ref">(?:(?!</sup>).)*</sup>)\s*([.,;])', r'\2\1', t, flags=re.S)
    # le texte entier dans une colonne : la photo et les sources tiennent dans l'autre
    i, j = t.index('<!--br--><div class="br-texte">'), t.index('<div class="art__share">')
    p = 0
    for m in re.finditer(r'<div\b|</div>', t[j:]):
        p += 1 if m[0] != "</div>" else -1
        if not p: j += m.end(); break
    t = t[:i] + '<!--br--><div class="br-col">' + t[i:j] + '</div><!--/br-->' + t[j:]
    bloc = _suite(slug)
    if bloc:
        t = _remplacer_div(t, '<div class="art__related">', bloc)
    return t

def article(t, slug=""):
    """Commun à toutes les pages de lecture (27/12) : la couleur de la rubrique, la date de
    chaque source, « Pourquoi cet article » plié. Aucun mot du texte ne change."""
    t = re.sub(r'(<body[^>]*class="[^"]*?) r--\w+', r'\1', t, count=1)
    # 36 pages de juin ont une étiquette de rubrique vide : on la remplit
    a = next((x for x in _articles() if x["slug"] == slug), None)
    if a and '<span class="art__cat"></span>' in t:
        c = a.get("categorie") or "societe"
        t = t.replace('<span class="art__cat"></span>', f'<span class="art__cat cat--{c}">{_NOMS_RUB.get(c, "Société")}</span>', 1)
    i, j = t.find('<div class="art">'), t.find('class="sources"')
    if 0 <= i < j:  # le texte seulement : ni les balises, ni les scripts
        t = t[:i] + re.sub(r'(?s)<script\b.*?</script>|<[^>]+>|([^<]+)', lambda m: soude(m[1]) if m[1] else m[0], t[i:j]) + t[j:]
    cat = re.search(r'class="art__cat cat--(\w+)', t)
    if cat:
        t = re.sub(r'(<body[^>]*class="pg3(?: breve)?)', lambda m: f"{m[1]} r--{cat[1]}", t, count=1)
    t = re.sub(r'(<li(?: id="source-\d+")?[^>]*>(?:(?!</li>).)*?</em> · )([^<·]+?)( · <a)', r'\1<span class="br-d">\2</span>\3', t, flags=re.S)
    t = re.sub(r'<details class="art__pli"><summary>|</summary><!--pli-->|</details><!--/pli-->', '', t)
    t = re.sub(r'(<div class="art__pourquoi">\s*)(<h3>.*?</h3>)(.*?)(\s*</div>)',
               r'\1<details class="art__pli"><summary>\2</summary><!--pli-->\3</details><!--/pli-->\4', t, count=1, flags=re.S)
    # « À lire aussi » des articles longs : mêmes titres, avec les cartes du site
    i = t.find('<div class="art__related">')
    if i >= 0 and "br-rail" not in t[i:]:
        connus = {a["slug"]: a for a in _articles()}
        slugs = dict.fromkeys(re.findall(r'href="/?articles/([^"/]+)\.html"', t[i:t.find("</main>", i)]))
        lies = [connus[s] for s in slugs if s in connus]
        if lies:
            t = _remplacer_div(t, '<div class="art__related">', _rail(lies))
    return t

def _remplacer_div(t, debut, nouveau):
    """Remplace un <div> entier en comptant les div imbriqués."""
    i = t.find(debut)
    if i < 0:
        return t
    p = 0
    for m in re.finditer(r'<div\b|</div>', t[i:]):
        p += 1 if m.group(0) != "</div>" else -1
        if p == 0:
            return t[:i] + nouveau + t[i + m.end():]
    return t

# Une carte fait 390 px de large. On annonce 620 : sur un écran Windows réglé à 125 ou 150 %, le
# navigateur gardait la photo de 480 px et l'étirait (floue, 01/01). À 100 %, il garde la petite.
TAILLE_CARTE = "620px"
V4 = '<link rel="stylesheet" href="/src/v4.css?v=17"/>'
def v4(t):
    """Feuille v4 après style.css, et retrait des emoji d'interface (15/12)."""
    t = re.sub(r'<link rel="stylesheet" href="/src/v4\.css[^"]*"/>', '', t)
    t, n = re.subn(r'(<link rel="stylesheet" href="/src/style\.css[^"]*"/?>)', lambda m: m.group(1) + V4, t, count=1)
    if not n:
        t = t.replace('</head>', V4 + '</head>', 1)
    t = t.replace('role="note">🤖 Rédigé par IA', 'role="note">Rédigé par IA')
    # « Écouter » ne lisait que le premier paragraphe de chaque section (23/12).
    t = t.replace("var p=h2.nextElementSibling;\n          if(p&&p.tagName==='P')nodes.push(p);",
                  "for(var p=h2.nextElementSibling;p&&p.tagName==='P';p=p.nextElementSibling)nodes.push(p);")
    return t


# ── Pages statiques en v4 (15/12) ─────────────────────────────────────────
# Chaque style en ligne CONNU du corps des pages (contact, méthode, à propos,
# corrections, mentions, 404, désabonnement, recherche, favoris) est remplacé
# par une classe définie dans src/v4.css. Le texte n'est jamais touché.
# Idempotent : après un passage il ne reste plus ces styles. Un style inconnu
# est laissé tel quel (jamais supprimé à l'aveugle).
STYLES_V4 = {
 # conteneurs
 "max-width:780px;margin:80px auto;padding:0 24px": "v4p",
 "max-width:760px;margin:60px auto;padding:0 20px 80px": "v4p",
 "max-width:680px;margin:80px auto;padding:0 24px": "v4p",
 "max-width:860px;margin:48px auto;padding:0 20px 80px": "v4p",
 "max-width:820px;margin:60px auto;padding:0 24px;min-height:60vh": "v4p",
 "max-width:640px;margin:100px auto;padding:0 24px;text-align:center": "v4p v4p--centre",
 "max-width:560px;margin:15vh auto 0;padding:0 24px;text-align:center": "v4p v4p--centre",
 # titres et chapeaux
 "font-size:.8rem;font-weight:700;letter-spacing:.1em;color:var(--muted);text-transform:uppercase": "v4p-kick",
 "font-size:2.6rem;font-weight:700;margin:12px 0 8px;line-height:1.2": "",
 "font-size:2.4rem;font-weight:700;margin:12px 0 8px;line-height:1.2": "",
 "font-size:2.2rem;font-weight:700;margin:12px 0 8px;line-height:1.2": "",
 "font-family:var(--font-serif,Georgia,serif);font-size:2rem;margin-bottom:8px": "",
 "font-family:var(--font-serif,Georgia,serif);font-size:2rem;margin-bottom:4px": "",
 "font-size:1.6rem;font-weight:700;margin:12px 0 8px": "",
 "font-size:1.6rem;font-weight:700;margin-bottom:20px": "",
 "font-family:Georgia,'Times New Roman',serif;font-size:1.6rem;margin-bottom:12px": "",
 "color:var(--muted);font-size:1.1rem;margin-bottom:56px;line-height:1.7": "v4p-lead",
 "color:var(--muted);font-size:1.05rem;margin-bottom:48px;line-height:1.7": "v4p-lead",
 "color:var(--muted);font-size:1rem;margin-bottom:40px;line-height:1.7": "v4p-lead",
 "color:var(--muted);line-height:1.7;margin-bottom:32px": "v4p-lead",
 "color:var(--muted);line-height:1.7;margin-bottom:8px": "v4p-lead",
 "color:var(--muted);font-size:13px;margin-bottom:48px": "v4p-date",
 "color:var(--muted);font-size:14px;margin-bottom:48px": "v4p-date",
 "font-size:13px;color:var(--muted);margin-bottom:32px": "v4p-fil",
 "font-size:1.3rem;font-weight:700;margin-bottom:24px;border-bottom:1px solid var(--rule);padding-bottom:12px": "",
 "font-size:1.5rem;font-weight:700;margin-bottom:24px;border-bottom:1px solid var(--rule);padding-bottom:16px": "",
 "font-size:1.5rem;font-weight:700;margin-bottom:24px;border-bottom:1px solid var(--rule);padding-bottom:16px;scroll-margin-top:90px": "",
 "font-size:1.5rem;font-weight:700;margin-bottom:32px;border-bottom:1px solid var(--rule);padding-bottom:16px": "",
 "font-size:1rem;font-weight:700;text-transform:uppercase;letter-spacing:.05em;border-bottom:2px solid var(--blue);padding-bottom:8px;margin-bottom:20px": "",
 "font-size:1rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase;color:var(--muted);margin-bottom:32px": "",
 "font-size:1rem;font-weight:700;margin-bottom:8px;color:var(--blue)": "",
 "font-size:1rem;font-weight:700;margin-bottom:8px": "",
 "font-size:1.05rem;font-weight:700;margin:0 0 12px;line-height:1.4;color:var(--ink)": "",
 "font-size:1.1rem;font-weight:700;margin-bottom:8px": "",
 "font-size:1.2rem;font-weight:700;margin-bottom:8px": "",
 # texte courant
 "margin-top:12px": "", "margin-top:16px": "", "margin-top:8px;padding-left:24px;line-height:1.9": "",
 "line-height:1.8;color:var(--muted);margin:0": "", "line-height:1.8;color:var(--muted);margin:0 0 16px": "",
 "margin:0 0 12px;font-size:.95rem;line-height:1.7": "", "line-height:1.8;color:var(--muted);margin-bottom:32px": "",
 "line-height:2.2;padding-left:20px;color:var(--muted);margin-bottom:40px": "",
 "color:var(--blue)": "", "color:var(--muted)": "", "color:var(--ink)": "", "margin:0 6px": "v4p-sep",
 "margin-top:8px;color:var(--muted);font-size:14px": "v4p-petit",
 "font-size:12px;color:var(--muted);margin-top:48px;border-top:1px solid var(--border);padding-top:20px": "v4p-note-bas",
 "margin-top:40px;font-size:.85rem;color:var(--muted)": "v4p-petit",
 # blocs
 "margin-bottom:40px": "v4p-bloc", "margin-bottom:56px": "v4p-bloc", "margin-bottom:64px": "v4p-bloc", "margin-bottom:120px": "v4p-bloc",
 "border-left:3px solid var(--blue);padding-left:24px;margin-bottom:56px": "v4p-citation",
 "border-left:3px solid var(--blue);padding-left:28px;margin-bottom:56px": "v4p-citation",
 "font-size:1rem;color:var(--ink);line-height:1.7;margin:0": "",
 "font-size:1.2rem;font-style:italic;color:var(--ink);line-height:1.7;margin:0": "v4p-cite",
 "font-size:.95rem;color:var(--muted);font-style:normal": "v4p-petit",
 "display:grid;grid-template-columns:1fr 1fr;gap:20px;margin-bottom:64px": "v4p-grille",
 "padding:20px;background:var(--white);border:1px solid var(--rule);border-radius:6px": "v4p-carte",
 "background:var(--white);border:1px solid var(--rule);border-radius:8px;padding:28px": "v4p-carte",
 "display:block;background:var(--white);border:1px solid var(--rule);border-radius:8px;padding:24px;text-decoration:none": "v4p-carte v4p-carte--lien",
 "font-weight:700;margin-bottom:6px;font-size:.9rem": "v4p-carte-t",
 "font-size:.75rem;font-weight:700;letter-spacing:.08em;color:var(--blue);text-transform:uppercase;margin-bottom:6px": "v4p-carte-k",
 "font-weight:600;color:var(--ink)": "v4p-carte-t",
 "font-size:.85rem;color:var(--muted);line-height:1.7;margin:0": "v4p-petit",
 "font-size:.9rem;color:var(--muted);line-height:1.7;margin:0": "v4p-petit",
 "font-size:1.5rem;margin-bottom:12px": "v4p-cache",
 "background:var(--sand);border-radius:8px;padding:40px;margin-bottom:64px": "v4p-sombre",
 "text-align:center": "",
 "font-size:2.2rem;font-weight:700;color:var(--ink)": "v4p-chiffre",
 "font-size:.85rem;color:var(--muted);margin-top:4px": "v4p-chiffre-l",
 "background:var(--white);border:1px solid var(--rule);border-radius:8px;padding:40px;text-align:center;margin-bottom:48px": "v4p-appel",
 "background:var(--white);border:1px solid var(--rule);border-radius:8px;padding:36px;text-align:center;margin-bottom:48px": "v4p-appel",
 "color:var(--muted);margin-bottom:24px;line-height:1.7": "", "color:var(--muted);margin-bottom:24px;font-size:.95rem": "",
 "border:1px solid var(--rule);border-left:4px solid var(--orange);border-radius:6px;padding:24px 28px;margin-bottom:24px": "v4p-retrait",
 "font-size:.75rem;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:var(--orange);margin-bottom:10px": "v4p-retrait-k",
 "margin:0;font-size:.85rem;color:var(--muted);line-height:1.6": "v4p-petit",
 "background:var(--light);border-radius:8px;padding:20px 24px;margin-bottom:64px;color:var(--muted)": "v4p-note",
 "font-size:.85rem;margin:0": "",
 "display:flex;gap:12px;justify-content:center;flex-wrap:wrap": "v4p-actions",
 "display:inline-block;padding:12px 28px;background:var(--blue);color:#fff;border-radius:4px;text-decoration:none;font-weight:600;font-size:.95rem": "v4p-btn",
 "display:inline-block;padding:12px 32px;background:var(--blue);color:#fff;border-radius:4px;text-decoration:none;font-weight:600;font-size:.95rem": "v4p-btn",
 "display:inline-block;padding:10px 24px;background:var(--blue);color:#fff;border-radius:var(--radius);font-size:14px;font-weight:600;text-decoration:none": "v4p-btn",
 "display:inline-block;padding:12px 28px;background:transparent;color:var(--blue);border:1px solid var(--blue);border-radius:4px;text-decoration:none;font-weight:600;font-size:.95rem": "v4p-btn v4p-btn--2",
 "font-size:4rem;font-weight:700;color:var(--blue);font-family:Georgia,serif": "v4p-404",
 "display:inline-flex;justify-content:center;margin-bottom:32px": "v4p-cache",
 "font-size:44px;margin-bottom:16px": "v4p-ok",
 "text-align:center;padding:60px 0;color:var(--muted);font-size:.9rem": "v4p-vide",
}
_STYLE_ATTR = re.compile(r'(<[a-zA-Z][^<>]*?)\sstyle="([^"]*)"([^<>]*>)')

def pages_v4(t):
    """Remplace dans <main> les styles en ligne connus par des classes v4."""
    m = re.search(r'<main[\s>].*?</main>', t, flags=re.S)
    if not m:
        return t
    def rempl(mm):
        avant, st, apres = mm.group(1), mm.group(2), mm.group(3)
        cle = st.strip().rstrip(";")
        if cle not in STYLES_V4:
            return mm.group(0)
        cl = STYLES_V4[cle]
        if not cl:
            return avant + apres
        tag = avant + apres
        if re.search(r'\sclass="', tag):
            return re.sub(r'\sclass="', ' class="' + cl + ' ', tag, count=1)
        return avant + ' class="' + cl + '"' + apres
    corps = _STYLE_ATTR.sub(rempl, m.group(0))
    return t[:m.start()] + corps + t[m.end():]

# Le script d'Umami vient de cloud.umami.is mais envoie les visites à
# gateway.umami.is : la CSP les bloquait toutes (autorisé par Nahil le 24/12).
UMAMI_ENVOI = "https://gateway.umami.is"
def compteur(t):
    """Ajoute l'adresse d'envoi d'Umami à `connect-src`, et rien d'autre."""
    def ouvrir(meta):
        return re.sub(r'connect-src [^;"]*', lambda d: d[0] if UMAMI_ENVOI in d[0] else d[0].replace(
            "https://cloud.umami.is", "https://cloud.umami.is " + UMAMI_ENVOI, 1), meta[0], count=1)
    return re.sub(r'<meta[^>]*Content-Security-Policy[^>]*>', ouvrir, t, count=1)

RACINE_COURANTE=[RACINE]
def main(racine=RACINE):
    RACINE_COURANTE[0]=racine
    fichiers = [f for f in list(racine.glob("*.html"))+list(racine.glob("categories/*.html"))+list(racine.glob("articles/*.html"))]
    for f in fichiers:
        avant = f.read_text(encoding="utf-8")
        apres = compteur(avant)
        if apres != avant:
            f.write_text(apres, encoding="utf-8")
        if f.name == "index.html" and f.parent == racine:
            une(f); continue  # la une garde sa barre, mais prend le menu plein écran
        if 'http-equiv="refresh"' in f.read_text(encoding="utf-8")[:3000]: continue
        traiter(f)
    print(f"[PAGES] barre v3 posée sur {len(fichiers)-1} pages")
if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else RACINE)
