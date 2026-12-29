# Cloudera Ontology Manager

[한국어](README.md) | **English**

A CAI Application that takes you from loading data to automatic or document-based ontology setup, access control and the ontology graph on one screen (Flask + HTML/CSS/JS).

For a walkthrough with screenshots, see the [main README](../README.en.md).

| Menu | What it does |
|---|---|
| Data load | Uploads data and DDL to an HDFS/Ozone folder and creates Impala Iceberg v2 tables (bulk / single) |
| Auto ontology | Suggests classifications, tags, terms, relationships and permissions from the table structure alone (and a few rows of data if you choose), with no documents. You review and apply them the same way as in Ontology setup |
| Ontology setup | Maps requirements and definition documents (docx, xlsx, md, txt) to tables and columns, suggests Atlas classifications (tags), terms and table relationships, and applies only what you confirm |
| Access control | Creates Ranger tag policies (allow reading / deny / mask) from the applied tags |
| Ontology graph | Shows tables read from Atlas, connected by relationships and lineage. Click a table to see its columns, tags, terms, Ranger policies and lineage. You can register and remove relationships |
| Admin | Basic settings: connection status, default connection and DB, LLM token. Advanced settings: Impala, storage (HDFS and Ozone), document search, ontology (Atlas and Ranger), LLM, tasks |

## Display language

By default the app follows the browser's language: Korean when it is Korean, and English otherwise. In the Display settings menu at the top right you can choose Browser, 한국어 or English, and the choice is saved in this browser. `?lang=ko` or `?lang=en` in the address takes priority over both.

- English text is keyed by the Korean sentence: `static/en.js` for the screens and `messages_en.json` for server messages. Write new text as `T('sentence')` (screens) or `tr("sentence")` (server) and add the English to these files. `tests/test_i18n.py` finds missing sentences.
- Tag descriptions and image descriptions written by the LLM also follow the display language. Saved data such as existing tasks, terms and document level names is not translated.

## Atlas·Ranger authentication (Admin > Advanced settings > Ontology)

- **Kerberos** (default): connects directly with the ticket of the person who deployed the app. Knox is not needed. Only people listed in `ADMIN_USERS` can use it, and the audit log records the deployer.
- **User name and password**: each person connects directly with their own account. The password is kept only in memory, for up to 8 hours.
- **Knox token**: use this when the addresses go through Knox.

## How Excel tables are read directly

If the header row has the names below, the table is copied as is, without the LLM. Other sheets are treated as text and read by the LLM.
Glossary (`Term`, `Definition`) / Tag mapping (`Table`, `Column`, `Tag`) / Permissions (`Tag`, `Permission`, `Role`, `Masking`) / Relationships (`Table`, `Column`, `Ref Table`, `Ref Column`, `Relation`)

## Table relationships

Relationships are stored on Atlas columns as the `JOIN_KEY` classification (attributes `refTable`, `refColumn`, `relationName`). You can change the name in Admin, and other classifications also appear in the graph if they have `refTable` and `refColumn` attributes. Up to 150 tables are drawn at a time.

Loaded source files (HDFS and Ozone) are recorded in Atlas as a `Process` (with `.om_load.` in its name) and shown as dashed boxes in the graph. For tables loaded earlier, connect them in Ontology graph > Relationships > Source file.

## Deployment

1. Put `ontology_manager/` in the project root.
2. New Application: Script `ontology_manager/run.py`, PBJ Workbench with Python 3.10 or later, 2 vCPU / 4 GiB, unauthenticated access off.
3. Environment variables: `IMPALA_CONNECTION_NAME`, `ADMIN_USERS` (comma-separated). The rest can be entered on the Admin screen.

## Permissions

- **Loading and connection settings** run with the Kerberos permissions of the person who deployed the app, so only `ADMIN_USERS` and the project owner can use them.
  If neither can be determined, everyone who can open the app can use them, so be sure to set `ADMIN_USERS`.
- **Atlas and Ranger** follow the authentication method above. Tokens and passwords are not saved to files.
- To create Ranger policies, the user needs policy administration permission for the tag service (`cm_tag`).
- All eight masking options in Cloudera are available (Redact, first/last 4, Hash, Nullify, year only, Unmasked, Custom). Custom is a SQL expression containing `{col}`; administrators can try it on a sample value before applying it. Unmasked goes to the top of the policy. Redact and first/last 4 leave Korean text visible in Impala (checked on 4.5), so use Hash, Nullify or Custom for Korean values.

## Environment variables (optional)

`ATLAS_URL` `RANGER_URL` `ATLAS_RANGER_AUTH`(kerberos, basic, knox) `RANGER_HIVE_SERVICE` `ATLAS_RELATION_TAG` `RANGER_TAG_SERVICE` `ATLAS_GLOSSARY` `KNOX_GATEWAY_URL` `KNOX_SSO_PATH` `KNOX_TOKEN_PATH` `CA_BUNDLE`
`LLM_BASE_URL` `LLM_MODEL` `LLM_AUTH`(cdp, token) `CDP_ENDPOINT_URL` `CDP_ACCESS_KEY_ID` `CDP_PRIVATE_KEY` `LLM_API_KEY` `ALLOWED_DATABASES` `ALLOWED_HDFS_PATHS`
`ALLOWED_OZONE_PATHS` `OZONE_SERVICE_ID` `LOCK_SETTINGS=1`(locks settings) `MAX_UPLOAD_MB`(default 2048)

Settings and task records are saved in `~/.ontology_manager/`.

## Tests

`pip install pytest && python -m pytest tests`. The tests use fake HDFS, Impala, Atlas, Ranger and LLM services, so they cannot check the permissions or API version differences of a real cluster.

## Document loading and document-level access control

Extracts text and images from PDF, Word, PowerPoint, Hangul (HWPX), TXT and MD files, and image files such as PNG and JPG, saves them with embeddings in OpenSearch (Cloudera Semantic Search), and sets the Ranger roles that can view each document. Only app administrators (`ADMIN_USERS` and the project owner) can use this.

- Preparation: connect OpenSearch and the embedding endpoint in Admin > Advanced settings > Document search, then set the roles for each level in Access control > Document access.
- Certificate: if OpenSearch uses its own CA, as another cluster does, select 'Check server certificate', compare the CA fingerprint and trust it. The CA is used only for the OpenSearch connection.
- Access: roles are saved in the `ranger_role` field used by document-level access control in 7.3.2 (Technical Preview). A document with no role is visible to everyone, so it is not saved. The Ranger plugin in OpenSearch does the actual blocking; use 'Check access control' to see whether it is on.
- Search: keyword (BM25), text vector and image vector searches run separately and are merged by rank (RRF). If a reranker is set, the top candidates are sorted again. Image vectors are used only when the question mentions a photo, picture, drawing, color or shape; image and text results then alternate.
- Figures in PDFs: line drawings are cut out exactly as they appear by drawing the page (`pdf_figures.py`, PDFium). A figure is attached to the chunk that shares the most text with its surroundings, together with the page number. Very small buttons and icons are left out, and tables may also be kept as pictures.
- Reading images: when on, the LLM reads the content, category, kind, color of each part, shape, visible text, other details such as material and brand, and state, and adds them to the search. For image files the main colors are computed even when it is off. These values are the judgment of the LLM and can be wrong.
- Image list: upload an Excel or CSV file with the images and the row whose file name (or number such as `EQ-001`) matches is attached as is. The first row holds the column names. With a `등급` or `class` column, each file can be saved with its own level.
- Indexing: uses the nori and ICU plugins when available, otherwise two-character pieces. Codes such as `RJ-104` are indexed whole in `text.ident`.
- Models: without a GPU, run `model_server/` as a CAI application to serve all three models ([guide](../model_server/README.md)).
- Indexes made by earlier versions can still be searched but not added to. Load the documents again under a new index name.
- Indexes: `docs_name` holds the text chunks and `docs_name_images` holds the images. The same roles are saved in both.
- Image links: the `text` of a chunk ends with `![document](/doc-image/index/imageID)`, and the `images` field contains `{id, url, page, caption, info}` (info lists the list details and image features as `[name, value]`). These are relative addresses, so a chatbot should provide the same path and return the image by calling `_search` (ids) with the permissions of the person asking. Do not use `GET /index/_doc/ID`, because document-level access control does not apply to it.
- Source files: choose an HDFS or Ozone folder when loading and files are kept as `folder/level/index/file name`; changing the level moves the file. Its location is in the `source_uri` field of each chunk. **Document-level access control applies to search only, not to the source files.** So each level has its own folder, and a Ranger policy (`cm_hdfs`, `cm_ozone`; the name starts with `OM docs `) is kept in step so that only the level's roles can read it. The app rewrites these policies from the level roles, so do not edit them in Ranger. Level folders in HDFS are created so that only the app account can open them (700); Ozone also needs read access on the volume and bucket. By default everyone without the roles is blocked on the level folders, even if another policy such as `all - path` allows them (Deny all other accesses; the app account is always allowed). If OpenSearch is on another cluster, both Rangers need roles with the same names. Change the service names with RANGER_HDFS_SERVICE and RANGER_OZONE_SERVICE. Files are written to the cluster of this app with the permissions of the person who deployed it.
- The names, roles and id lists of loaded documents are in `documents.json` in the app data folder. They are needed to change roles and delete documents, so do not delete this file.
- Environment variables (optional): OPENSEARCH_URL, OPENSEARCH_AUTH (kerberos/basic/knox), OPENSEARCH_USER, OPENSEARCH_PASSWORD, EMBED_BASE_URL, EMBED_MODEL, EMBED_INPUT (none/e5/nvidia), EMBED_API_KEY, IMAGE_EMBED_MODEL, IMAGE_EMBED_BASE_URL, RERANK_MODEL, RERANK_BASE_URL, RERANK_TOP (30)
