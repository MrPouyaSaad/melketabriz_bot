curl -sL "https://www.melketabriz.com/property/61357" -o /tmp/prop.html
grep -oE "https://[^\"']*webp" /tmp/prop.html | head -3