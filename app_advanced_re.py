import os
import re
import spacy
from flask import Flask, request, jsonify, send_from_directory
from dotenv import load_dotenv
from neo4j import GraphDatabase
from PyPDF2 import PdfReader
from transformers import pipeline

load_dotenv()

app = Flask(__name__)
UPLOAD_FOLDER = 'uploads'
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

# Load models
# Using RoBERTa for high-accuracy NER
ner_pipeline = pipeline("ner", model="BSC-LT/roberta-base-bne-capitel-ner-plus", grouped_entities=True)
# Using spaCy for sentence segmentation and dependency parsing
nlp_parser = spacy.load('es_core_news_sm')

# Neo4j connection
uri = os.getenv("NEO4J_URI")
user = os.getenv("NEO4J_USER")
password = os.getenv("NEO4J_PASSWORD")
driver = GraphDatabase.driver(uri, auth=(user, password))

def get_db():
    return driver.session()

@app.route('/')
def index():
    return send_from_directory('.', 'index.html')

@app.route('/upload', methods=['POST'])
def upload_file():
    if 'file' not in request.files:
        return jsonify({"error": "No file part"}), 400
    file = request.files['file']
    if file.filename == '':
        return jsonify({"error": "No selected file"}), 400
    if file:
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], file.filename)
        file.save(filepath)
        process_and_store_advanced(filepath)
        return jsonify({"message": "File processed and advanced entity graph created."})

def get_verb_relation(doc, ent1, ent2):
    """Find the verb connecting two entities based on dependency parsing."""
    # Find the tokens for the entities
    ent1_token = None
    ent2_token = None
    for token in doc:
        if token.text in ent1['word']:
            ent1_token = token
        if token.text in ent2['word']:
            ent2_token = token
    
    if not ent1_token or not ent2_token:
        return "RELATED_TO"

    # Find common ancestor
    ancestors = list(ent1_token.ancestors)
    for token in ent2_token.ancestors:
        if token in ancestors:
            # If the ancestor is a verb, it's our relationship
            if token.pos_ == "VERB":
                return token.lemma_
            # Otherwise, find the head verb of the ancestor
            if token.head.pos_ == "VERB":
                return token.head.lemma_
    return "RELATED_TO"


def process_and_store_advanced(filepath):
    text = ""
    if filepath.lower().endswith('.pdf'):
        reader = PdfReader(filepath)
        for page in reader.pages:
            text += page.extract_text() or ""
    else:
        with open(filepath, 'r', encoding='utf-8') as f:
            text = f.read()

    # 1. Chunk Deduplication
    doc = nlp_parser(text)
    unique_sentences = list(set([sent.text.strip() for sent in doc.sents if sent.text.strip()]))
    
    db = get_db()
    db.run("MATCH (n) DETACH DELETE n")

    for sent_text in unique_sentences:
        # 2. High-accuracy NER
        entities = ner_pipeline(sent_text)
        if not entities:
            continue

        # 3. Relation Extraction using spaCy's parser
        parsed_sent = nlp_parser(sent_text)

        # Store entities
        for entity in entities:
            db.run("""
                MERGE (e:Entity {name: $name})
                SET e.type = $type
            """, name=entity['word'], type=entity['entity_group'])

        # Store relationships
        for i in range(len(entities)):
            for j in range(i + 1, len(entities)):
                ent1 = entities[i]
                ent2 = entities[j]
                
                # Find a meaningful relation
                relation = get_verb_relation(parsed_sent, ent1, ent2)
                
                db.run(f"""
                    MATCH (e1:Entity {{name: $name1}})
                    MATCH (e2:Entity {{name: $name2}})
                    MERGE (e1)-[:{relation.upper()}]->(e2)
                """, name1=ent1['word'], name2=ent2['word'])
    db.close()

@app.route('/graph_data', methods=['GET'])
def get_graph_data():
    db = get_db()
    result = db.run("""
        MATCH (e1:Entity)-[r]->(e2:Entity)
        RETURN e1.name AS source, e1.type AS sourceType,
               type(r) AS relation,
               e2.name AS target, e2.type AS targetType
    """)

    nodes = {}
    links = []
    for record in result:
        source_name = record["source"]
        target_name = record["target"]
        if source_name not in nodes:
            nodes[source_name] = {"id": source_name, "type": record["sourceType"]}
        if target_name not in nodes:
            nodes[target_name] = {"id": target_name, "type": record["targetType"]}
        
        links.append({"source": source_name, "target": target_name, "type": record["relation"]})

    db.close()
    return jsonify({"nodes": list(nodes.values()), "links": links})

if __name__ == '__main__':
    app.run(debug=True, port=5005)
