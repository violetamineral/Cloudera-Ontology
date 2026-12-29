# Cloudera Ontology Manager (AMP)

[한국어](README.md) | **English**

This Cloudera AI app takes you from loading data to automatic or document-based ontology setup, access control and the ontology graph on one screen. The screens are shown in Korean or English, following the browser's language. For a description of the features, see [ontology_manager/README.en.md](ontology_manager/README.en.md).

## How it works, screen by screen

These example screens use manufacturing test data: four tables for products, workers, production and quality inspection. The data itself is in Korean. You only need one of steps 2 and 3.

### 1. Data load
Drop in data files and DDL, and the app matches them to tables by file name. **Check** shows the DDL before anything runs; then you load the files as Iceberg tables.

![Data load screen](docs/images/en-1-load.jpg)

### 2. Auto ontology (when you have no documents)
The LLM reads table names, columns and comments, and suggests classifications (tags), terms, relationships and permissions. Check the evidence, edit or clear any item, then apply to Atlas.

![Auto ontology screen](docs/images/en-2-auto.jpg)

### 3. Ontology setup (when you have work instructions or a glossary)
Upload documents to map their content to tables and columns. Excel tables are read directly and Word documents are read by the LLM. Each suggestion shows the part of the document it came from.

![Ontology setup screen](docs/images/en-3-setup.jpg)

### 4. Access control
For each tag, choose allow, deny or mask and who it applies to. Every masking option in Cloudera is available, including Custom expressions. Review it with **Preview**, then apply it as a Ranger tag policy.

![Access control screen](docs/images/en-4-access.jpg)

### 5. Ontology graph
Shows what you applied as relationships between tables. Click a table to show the source file it was loaded from as a dashed box.

![Ontology graph screen](docs/images/en-5-graph.jpg)

The details on the same screen list tags and terms by column, relationships, Ranger policies and lineage. Lineage links source, load, staging, table and usage as circles; select a circle for its details. Select a business term below the graph to highlight its tables.

![Table details and lineage screen](docs/images/en-6-detail.jpg)

## Deployment

**From a Git repository**: Put this folder in a Git repository. Then deploy it from an external repository in AMPs in Cloudera AI Workbench, or enter the repository address under AMP when you create a new project. To add it to the AMP catalog, add the catalog in Site Administration > AMPs. It must be possible to `git clone` the repository without logging in.

**From a zip file**: If you cannot use Git, upload the zip as local files for a new project. If the installation steps do not start automatically, do the following yourself.
1. Run `setup/install_dependencies.py` in a session (PBJ Workbench, Python 3.12)
2. Applications > New Application, Script `ontology_manager/run.py`, 2 vCPU / 4 GiB. For the environment variables, see `.project-metadata.yaml`

## Before you deploy

- To connect with Kerberos, the person deploying the app must first authenticate in User Settings > Hadoop Authentication.
- Python packages must be available for download (pypi.org or an internal mirror).
- If you do not know the addresses, you can leave them empty, deploy, and enter them later on the app's Admin screen.

## Secrets

Do not put passwords, tokens or the CDP Private Key in the AMP settings. Collaborators can see project environment variables. Enter them on the app's Admin screen after deployment. They are kept only in memory, so you must enter them again after the app restarts.
