"""Pose la barre et le pied de page de la une v3 sur toutes les pages du site.
Idempotent : relançable après chaque rebuild ou génération d'article."""
import re, sys, pathlib
RACINE = pathlib.Path(__file__).resolve().parent.parent if '__file__' in globals() else pathlib.Path('.').resolve()
LOGO = '<svg class="brand__icon" width="28" height="28" viewBox="0 0 200 200" aria-hidden="true" focusable="false"><rect width="200" height="200" rx="28" fill="#141416"/><circle cx="100" cy="100" r="72" fill="none" stroke="#6C85BD" stroke-width="4"/><circle cx="28" cy="100" r="7" fill="#6C85BD"/><circle cx="172" cy="100" r="7" fill="#6C85BD"/><text x="84" y="132" font-family="Georgia,\'Times New Roman\',serif" font-size="92" font-weight="700" fill="#F1EFE8" text-anchor="middle">l</text><text x="128" y="132" font-family="Georgia,\'Times New Roman\',serif" font-size="92" font-weight="700" fill="#6C85BD" text-anchor="middle">f</text></svg>'
RUB = [("breves","Brèves"),("categories/societe","Société"),("categories/science","Science"),("categories/economie","Économie"),("categories/tech","Tech"),("categories/sante","Santé"),("categories/environnement","Environnement")]
SOC = [("https://www.instagram.com/lesfaits.info/","Instagram"),("https://vm.tiktok.com/ZNREEtbKk/","TikTok"),("https://x.com/Lesfaitsinfo","X"),("https://www.linkedin.com/in/lesfaits-info-37b377420/","LinkedIn")]
L = lambda h,t: f'<a href="/{h}.html">{t}</a>'
S = lambda h,t: f'<a href="{h}" target="_blank" rel="noopener">{t}</a>'
BARRE = ('<!--pg3-barre--><div class="pg3-bar"><div class="pg3-in"><a href="/" class="pg3-brand">'+LOGO+'<span><b>les</b>faits</span></a>'
  '<nav class="pg3-nav">'+"".join(L(h,t) for h,t in RUB)+L("archive","Tous les articles")+L("methode","Méthode")+'</nav>'
  '<span class="pg3-r"><a class="pg3-ico" href="/recherche.html" aria-label="Rechercher"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg></a>'
  '<button class="pg3-menu-b" id="pg3b" aria-expanded="false">Menu</button><a class="pg3-abo" href="/#newsletter">Newsletter gratuite</a></span></div>'
  '<nav class="pg3-menu" id="pg3m"><b>Rubriques</b>'+"".join(L(h,t) for h,t in RUB)+'<b>Le journal</b>'+L("archive","Tous les articles")+L("methode","Notre méthode")+L("corrections","Corrections")+L("favoris","Favoris")+L("a-propos","À propos")+L("contact","Contact")+'<b>Réseaux</b>'+"".join(S(h,t) for h,t in SOC)+'</nav></div>'
  '<script>(function(){var b=document.getElementById("pg3b"),m=document.getElementById("pg3m");b.onclick=function(e){e.stopPropagation();var o=m.classList.toggle("o");b.setAttribute("aria-expanded",o)};document.addEventListener("click",function(e){if(!m.contains(e.target))m.classList.remove("o")})})();</script><!--/pg3-barre-->')
PIED = ('<!--pg3-pied--><footer class="pg3-foot"><div class="pg3-in"><div class="pg3-fb"><a href="/" class="pg3-brand">'+LOGO+'<span><b>les</b>faits</span></a><p>Journal français rédigé par IA, vérifié en trois passes. Sans publicité, sans actionnaires, sans cookie de pistage.</p></div>'
  '<div><h4>Rubriques</h4>'+"".join(L(h,t) for h,t in RUB)+'</div>'
  '<div><h4>Le journal</h4>'+L("archive","Tous les articles")+L("methode","Notre méthode")+L("corrections","Corrections publiques")+L("a-propos","À propos")+'<a href="/feed.xml">Flux RSS</a><a href="/#newsletter">Newsletter</a></div>'
  '<div><h4>Réseaux</h4>'+"".join(S(h,t) for h,t in SOC)+'</div>'
  '<div><h4>Contact</h4>'+L("contact","Nous écrire")+'<a href="/contact.html#erreur">Signaler une erreur</a>'+L("mentions-legales","Mentions légales")+L("confidentialite","Confidentialité")+L("cgu","CGU")+'</div></div>'
  '<div class="pg3-in pg3-bas"><span>© Les Faits · CC BY-NC-ND 4.0</span><span>Protocole éditorial v1.2</span></div></footer><!--/pg3-pied-->')

def traiter(p):
    t = p.read_text(encoding="utf-8"); o = t
    t = re.sub(r'<!--pg3-barre-->.*?<!--/pg3-barre-->', '', t, flags=re.S)
    t = re.sub(r'<!--pg3-pied-->.*?<!--/pg3-pied-->', '', t, flags=re.S)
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
    if t != o: p.write_text(t, encoding="utf-8")

def main(racine=RACINE):
    fichiers = [f for f in list(racine.glob("*.html"))+list(racine.glob("categories/*.html"))+list(racine.glob("articles/*.html"))]
    for f in fichiers:
        if f.name == "index.html" and f.parent == racine: continue  # la une a sa propre barre
        if 'http-equiv="refresh"' in f.read_text(encoding="utf-8")[:3000]: continue
        traiter(f)
    print(f"[PAGES] barre v3 posée sur {len(fichiers)-1} pages")
if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else RACINE)
