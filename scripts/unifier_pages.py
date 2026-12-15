"""Pose la barre et le pied de page de la une v3 sur toutes les pages du site.
Idempotent : relançable après chaque rebuild ou génération d'article."""
import re, sys, pathlib
RACINE = pathlib.Path(__file__).resolve().parent.parent if '__file__' in globals() else pathlib.Path('.').resolve()
LOGO = '<svg class="brand__icon" width="28" height="28" viewBox="0 0 200 200" aria-hidden="true" focusable="false"><rect width="200" height="200" rx="28" fill="#141416"/><circle cx="100" cy="100" r="72" fill="none" stroke="#6C85BD" stroke-width="4"/><circle cx="28" cy="100" r="7" fill="#6C85BD"/><circle cx="172" cy="100" r="7" fill="#6C85BD"/><text x="84" y="132" font-family="Georgia,\'Times New Roman\',serif" font-size="92" font-weight="700" fill="#F1EFE8" text-anchor="middle">l</text><text x="128" y="132" font-family="Georgia,\'Times New Roman\',serif" font-size="92" font-weight="700" fill="#6C85BD" text-anchor="middle">f</text></svg>'
RUB = [("breves","Brèves"),("categories/societe","Société"),("categories/science","Science"),("categories/economie","Économie"),("categories/tech","Tech"),("categories/sante","Santé"),("categories/environnement","Environnement")]
SOC = [("https://www.instagram.com/lesfaits.info/","Instagram"),("https://vm.tiktok.com/ZNREEtbKk/","TikTok"),("https://x.com/Lesfaitsinfo","X"),("https://www.linkedin.com/in/lesfaits-info-37b377420/","LinkedIn")]
L = lambda h,t: f'<a href="/{h}.html">{t}</a>'
S = lambda h,t: f'<a href="{h}" target="_blank" rel="noopener">{t}</a>'
JS = r"""(function(){var $=function(i){return document.getElementById(i)},C={societe:"Société",science:"Science",economie:"Économie",tech:"Tech",sante:"Santé",environnement:"Environnement"},D=null;
function ouvre(o){o.classList.add("o");o.setAttribute("aria-hidden","false");document.documentElement.style.overflow="hidden"}
function ferme(){document.querySelectorAll(".pg3-ov.o").forEach(function(o){o.classList.remove("o");o.setAttribute("aria-hidden","true")});document.documentElement.style.overflow=""}
function data(cb){if(D)return cb(D);fetch("/data/articles.json").then(function(r){return r.json()}).then(function(d){D=(Array.isArray(d)?d:d.articles||[]);cb(D)})}
window.pg3Carte=function(a,grand){var c=C[a.categorie]||"";return '<a class="k-c'+(grand?' k-g':'')+'" href="/articles/'+a.slug+'.html"><div class="k-im k-'+a.categorie+'"><img loading="lazy" src="/assets/images/'+a.slug+(grand?'':'-480')+'.webp" alt="" onerror="this.remove()"><span>'+c+'</span></div><div class="k-tx"><span class="k-m">'+c+' · '+(a.date||"").split(",")[0]+(a.format==="breve"?' · Brève':'')+'</span><h3>'+a.titre+'</h3></div></a>'};
window.pg3Data=data;
$("pg3b").onclick=function(){ouvre($("pg3m"))};$("pg3s").onclick=function(){ouvre($("pg3r"));setTimeout(function(){$("pg3q").focus()},60);data(function(){})};
document.querySelectorAll(".pg3-x").forEach(function(b){b.onclick=ferme});document.addEventListener("keydown",function(e){if(e.key==="Escape")ferme()});
var n=function(t){return (t||"").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g,"")};
$("pg3q").oninput=function(){var q=n(this.value.trim());data(function(d){if(q.length<2){$("pg3qr").innerHTML="";$("pg3qn").textContent="";return}var r=d.filter(function(a){return n(a.titre+" "+[].concat(a.resume||[]).join(" ")+" "+(C[a.categorie]||"")).indexOf(q)>=0});$("pg3qn").textContent=r.length+" résultat"+(r.length>1?"s":"");$("pg3qr").innerHTML=r.slice(0,24).map(function(a){return pg3Carte(a)}).join("")})};
})();"""
BARRE = ('<!--pg3-barre--><div class="pg3-bar"><div class="pg3-in"><a href="/" class="pg3-brand">'+LOGO+'<span><b>les</b>faits</span></a>'
  '<nav class="pg3-nav">'+L("archive","Articles")+L("breves","Brèves")+"".join(L(h,t) for h,t in RUB[1:])+L("methode","Méthode")+'</nav>'
  '<span class="pg3-r"><button class="pg3-t" id="pg3s" aria-label="Rechercher"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>Rechercher</button>'
  '<button class="pg3-t" id="pg3b" aria-expanded="false"><i></i><i></i>Menu</button><a class="pg3-nl" href="/#newsletter">Newsletter</a></span></div></div>'
  '<div class="pg3-ov" id="pg3m" aria-hidden="true"><div class="pg3-in pg3-ovh"><a href="/" class="pg3-brand">'+LOGO+'<span><b>les</b>faits</span></a><button class="pg3-t pg3-x">Fermer</button></div>'
  '<div class="pg3-in pg3-ovc"><nav class="pg3-gros"><a href="/">À la une</a>'+L("archive","Articles")+L("breves","Brèves")+L("methode","Méthode")+L("a-propos","À propos")+L("contact","Contact")+'</nav>'
  '<div class="pg3-cols"><div><p>Rubriques</p>'+"".join(L(h,t) for h,t in RUB[1:])+'</div><div><p>Le journal</p>'+L("corrections","Corrections publiques")+L("favoris","Mes favoris")+'<a href="/#newsletter">Newsletter gratuite</a><a href="/feed.xml">Flux RSS</a>'+L("contact","Signaler une erreur")+L("mentions-legales","Mentions légales")+'</div><div><p>Réseaux</p>'+"".join(S(h,t) for h,t in SOC)+'</div></div></div></div>'
  '<div class="pg3-ov" id="pg3r" aria-hidden="true"><div class="pg3-in pg3-ovh"><a href="/" class="pg3-brand">'+LOGO+'<span><b>les</b>faits</span></a><button class="pg3-t pg3-x">Fermer</button></div>'
  '<div class="pg3-in"><input id="pg3q" class="pg3-q" type="search" placeholder="Rechercher un sujet, un lieu, un nom…" autocomplete="off"><p class="pg3-qn" id="pg3qn"></p><div class="k-grid k-petit" id="pg3qr"></div></div></div>'
  '<script>'+JS+'</script><!--/pg3-barre-->')
PIED = ('<!--pg3-pied--><footer class="pg3-foot"><div class="pg3-in"><div class="pg3-fb"><a href="/" class="pg3-brand">'+LOGO+'<span><b>les</b>faits</span></a><p>Journal français rédigé par IA, vérifié en trois passes. Sans publicité, sans actionnaires, sans cookie de pistage.</p></div>'
  '<div><h4>Rubriques</h4>'+"".join(L(h,t) for h,t in RUB)+'</div>'
  '<div><h4>Le journal</h4>'+L("archive","Tous les articles")+L("methode","Notre méthode")+L("corrections","Corrections publiques")+L("a-propos","À propos")+'<a href="/feed.xml">Flux RSS</a><a href="/#newsletter">Newsletter</a></div>'
  '<div><h4>Réseaux</h4>'+"".join(S(h,t) for h,t in SOC)+'</div>'
  '<div><h4>Contact</h4>'+L("contact","Nous écrire")+'<a href="/contact.html#erreur">Signaler une erreur</a>'+L("mentions-legales","Mentions légales")+L("confidentialite","Confidentialité")+L("cgu","CGU")+'</div></div>'
  '<div class="pg3-in pg3-bas"><span>© Les Faits · CC BY-NC-ND 4.0</span><span>Protocole éditorial v1.2</span></div></footer><!--/pg3-pied-->')

KIOSQUE = {
 "breves.html": ("Brèves", "Le fait du jour en 150 mots, avec le même protocole de vérification qu'un article.", "breve"),
 "archive.html": ("Articles", "Les articles complets, sourcés et vérifiés en trois passes, du plus récent au plus ancien.", "article"),
}
def kiosque(titre, sous, mode):
    filtres = '<button class="on" data-c="">Tout</button>' + "".join(f'<button data-c="{h.split("/")[-1]}">{t}</button>' for h,t in RUB[1:])
    return ('<main class="k-page"><div class="pg3-in"><header class="k-tete"><h1>'+titre+'</h1><p>'+sous+' <b id="k-n"></b></p></header>'
      '<div class="k-filtres" id="k-f">'+filtres+'</div><div class="k-grid" id="k-g"></div></div>'
      '<script>(function(){var M="'+mode+'",g=document.getElementById("k-g"),cat=new URLSearchParams(location.search).get("cat")||"";'
      'function rendu(){pg3Data(function(d){var l=d.slice().filter(function(a){return (M==="breve"?a.format==="breve":a.format!=="breve")&&(!cat||a.categorie===cat)});'
      'document.getElementById("k-n").innerHTML=l.length+(M==="breve"?" brèves":" articles")+" · "+(M==="breve"?"<a href=/archive.html>voir les articles</a>":"<a href=/breves.html>voir les brèves</a>");g.innerHTML=l.map(function(a,i){return pg3Carte(a,i===0)}).join("");'
      'document.querySelectorAll("#k-f button").forEach(function(b){b.classList.toggle("on",b.dataset.c===cat)})})}'
      'document.querySelectorAll("#k-f button").forEach(function(b){b.onclick=function(){cat=b.dataset.c;history.replaceState(null,"",cat?"?cat="+cat:location.pathname);rendu()}});rendu()})();</script>\n</main>')

def traiter(p):
    t = p.read_text(encoding="utf-8"); o = t
    t = re.sub(r'<!--pg3-barre-->.*?<!--/pg3-barre-->', '', t, flags=re.S)
    t = re.sub(r'<!--pg3-pied-->.*?<!--/pg3-pied-->', '', t, flags=re.S)
    if p.name in KIOSQUE and p.parent == RACINE_COURANTE[0]:
        t = re.sub(r'<main[\s>].*?\n</main>', lambda m: kiosque(*KIOSQUE[p.name]), t, count=1, flags=re.S)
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
    t = v4(t)
    p.write_text(t, encoding="utf-8")

V4 = '<link rel="stylesheet" href="/src/v4.css?v=1"/>'
def v4(t):
    """Feuille v4 après style.css, et retrait des emoji d'interface (15/12)."""
    t = re.sub(r'<link rel="stylesheet" href="/src/v4\.css[^"]*"/>', '', t)
    t, n = re.subn(r'(<link rel="stylesheet" href="/src/style\.css[^"]*"/?>)', lambda m: m.group(1) + V4, t, count=1)
    if not n:
        t = t.replace('</head>', V4 + '</head>', 1)
    t = t.replace('role="note">🤖 Rédigé par IA', 'role="note">Rédigé par IA')
    return t

RACINE_COURANTE=[RACINE]
def main(racine=RACINE):
    RACINE_COURANTE[0]=racine
    fichiers = [f for f in list(racine.glob("*.html"))+list(racine.glob("categories/*.html"))+list(racine.glob("articles/*.html"))]
    for f in fichiers:
        if f.name == "index.html" and f.parent == racine:
            une(f); continue  # la une garde sa barre, mais prend le menu plein écran
        if 'http-equiv="refresh"' in f.read_text(encoding="utf-8")[:3000]: continue
        traiter(f)
    print(f"[PAGES] barre v3 posée sur {len(fichiers)-1} pages")
if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else RACINE)
