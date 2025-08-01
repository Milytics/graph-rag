import os
import re
import spacy
from flask import Flask, request, jsonify, send_from_directory
from dotenv import load_dotenv
from neo4j import GraphDatabase
from PyPDF2 import PdfReader

load_dotenv()

app = Flask(__name__)
UPLOAD_FOLDER = 'uploads'
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

# Load Spanish spaCy model}
# modelo dep: es_dep_news_trf (no funciona)
# modelo simple: es_core_news_sm (funciona)
nlp = spacy.load('es_core_news_sm')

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
        process_and_store_entities(filepath)
        return jsonify({"message": "File processed and entity graph created."})

def process_and_store_entities(filepath):
    print("--- [DEBUG] Starting to process file ---")
    text = ""
    if filepath.lower().endswith('.pdf'):
        try:
            reader = PdfReader(filepath)
            for page in reader.pages:
                text += page.extract_text() or ""
        except Exception as e:
            print(f"--- [DEBUG] Error reading PDF {filepath}: {e} ---")
            return
    else:
        with open(filepath, 'r', encoding='utf-8') as f:
            text = f.read()

    print(f"--- [DEBUG] Text extracted (first 200 chars): {text[:200]} ---")
    doc = nlp(text)
    print(f"--- [DEBUG] spaCy doc created. Found {len(list(doc.sents))} sentences. ---")
    
    db = get_db()
    print("--- [DEBUG] Clearing old graph data from Neo4j ---")
    db.run("MATCH (n) DETACH DELETE n")

    chunk_id_counter = 0
    total_entities_found = 0
    for sent in doc.sents:
        chunk_id = chunk_id_counter
        db.run("CREATE (c:Chunk {id: $id, text: $text})", id=chunk_id, text=sent.text)
        
        sent_entities = sent.ents
        # If no entities found, fallback to noun chunks
        if not sent_entities:
            entities_to_process = list(sent.noun_chunks) # Convert generator to list
            entity_label = "CONCEPT"
        else:
            entities_to_process = sent_entities
            entity_label = None # Will use the entity's actual label

        if entities_to_process:
            print(f"--- [DEBUG] Processing entities/concepts in sentence {chunk_id}: {[e.text for e in entities_to_process]} ---")
            total_entities_found += len(entities_to_process)

        for ent in entities_to_process:
            label = entity_label if entity_label else ent.label_
            db.run("""
                MERGE (e:Entity {name: $name, type: $type})
                WITH e
                MATCH (c:Chunk {id: $chunk_id})
                MERGE (e)-[:MENTIONED_IN {sentence: $sentence}]->(c)
            """, name=ent.text, type=label, chunk_id=chunk_id, sentence=sent.text)

        # Create relationships between co-occurring entities/concepts
        for i in range(len(entities_to_process)):
            for j in range(i + 1, len(entities_to_process)):
                ent1 = entities_to_process[i]
                ent2 = entities_to_process[j]
                label1 = entity_label if entity_label else ent1.label_
                label2 = entity_label if entity_label else ent2.label_
                db.run("""
                    MATCH (e1:Entity {name: $name1, type: $type1})
                    MATCH (e2:Entity {name: $name2, type: $type2})
                    MERGE (e1)-[:RELATED_TO]-(e2)
                """, name1=ent1.text, type1=label1, name2=ent2.text, type2=label2)
        
        chunk_id_counter += 1
        
    print(f"--- [DEBUG] Finished processing. Total entities found: {total_entities_found}. Total chunks: {chunk_id_counter} ---")
    db.close()

@app.route('/graph_data', methods=['GET'])
def get_graph_data():
    print("--- [DEBUG] Request received for /graph_data ---")
    db = get_db()
    result = db.run("""
        MATCH (e1:Entity)-[r:RELATED_TO]->(e2:Entity)
        RETURN e1.name AS source, e1.type AS sourceType, 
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
        
        links.append({"source": source_name, "target": target_name, "type": "RELATED_TO"})

    graph_response = {"nodes": list(nodes.values()), "links": links}
    print(f"--- [DEBUG] Sending graph data to frontend: {graph_response} ---")
    
    db.close()
    return jsonify(graph_response)

if __name__ == '__main__':
    app.run(debug=True, port=5004)
