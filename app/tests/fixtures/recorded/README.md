# Réponses enregistrées

Ces fichiers sont de vraies réponses des services, enregistrées le 22 décembre 2026
et laissées telles quelles. Les tests les relisent sans toucher au réseau. Pour en
mettre une à jour, rappeler l'adresse indiquée ; ne pas modifier un fichier à la main.

| Fichier | Requête |
| --- | --- |
| `gallica_search.xml` | `openapi.bnf.fr/recherche/sru/gallica/1.0.0/sru?query=dc.title all "dante"&startRecord=1&maximumRecords=6` |
| `gallica_search_last_page.xml` | même service, `query=dc.title all "dante convito"&maximumRecords=24` (4 résultats) |
| `gallica_search_partner.xml` | même service, `query=dc.type all "monographie" not provenance adj "bnf.fr"&maximumRecords=1` |
| `gallica_notice.xml` | `openapi.bnf.fr/document/oaidc/gallica/1.0.0/OAIRecord?ark=ark:/12148/btv1b55002481n` |
| `gallica_notice_unknown.json` | même service, `ark:/12148/bpt6k1512248m` (HTTP 404) |
| `gallica_manifest_v3.json` | `openapi.bnf.fr/iiif/presentation/v3/ark:/12148/btv1b55002481n/manifest.json` |
| `bodleian_search_page{1,2,3}.json` | `digital.bodleian.ox.ac.uk/search/?q=dante&page=N` (44 résultats, 20 par page) |
| `bodleian_search_empty.json` | `digital.bodleian.ox.ac.uk/search/?q=zzzqqq` |
| `bodleian_object.json` | `digital.bodleian.ox.ac.uk/objects/cb1df5f1-7435-468b-8860-d56db988b929/` |
| `europeana_search.json` | `api.europeana.eu/record/v2/search.json?query=dante&rows=6&profile=rich` |
| `europeana_search_creator_uris.json` | même service, `query=dante convito&start=2&rows=4` (auteurs donnés par des URI) |
| `europeana_record_without_media.json` | même service, un objet sans `edmIsShownBy` |
| `europeana_manifest_v2.json` | `iiif.europeana.eu/presentation/446/LO10352360/manifest` |
| `europeana_manifest_without_canvas.json` | le manifeste de l'objet sans `edmIsShownBy` |

La clé `api2demo` visible dans les réponses d'Europeana est sa clé publique de
démonstration. Elle est gardée exprès : un test vérifie qu'elle ne ressort jamais
dans les données normalisées.
