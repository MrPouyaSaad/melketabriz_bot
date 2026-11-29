curl -sL "https://www.melketabriz.com/p/61357" -o /tmp/p.html
grep -oE "images/[^\"']*webp" /tmp/p.html | head -3