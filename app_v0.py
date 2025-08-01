import os
from flask import Flask, request, jsonify, send_from_directory
from dotenv import load_dotenv
from neo4j import GraphDatabase
from sentence_transformers import SentenceTransformer
import re
from PyPDF2 import PdfReader

load_dotenv()

app = Flask(__name__)
UPLOAD_FOLDER = 'uploads'
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

# Initialize Sentence Transformer model
model = SentenceTransformer('all-MiniLM-L6-v2')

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
        
        # Process and store in Neo4j
        process_and_store(filepath)
        
        return jsonify({"message": "File processed and graph created."})

from PyPDF2 import PdfReader

from sklearn.metrics.pairwise import cosine_similarity

def process_and_store(filepath):
    text = ""
    if filepath.lower().endswith('.pdf'):
        try:
            reader = PdfReader(filepath)
            for page in reader.pages:
                text += page.extract_text() or ""
        except Exception as e:
            print(f"Error reading PDF {filepath}: {e}")
            return
    else:
        with open(filepath, 'r', encoding='utf-8') as f:
            text = f.read()

    # Simple sentence tokenization
    sentences = re.split(r'(?<!\w\.\w.)(?<![A-Z][a-z]\.)(?<=\.|\?)\s', text)
    sentences = [s.strip() for s in sentences if s.strip()]
    
    # Generate embeddings
    embeddings = model.encode(sentences)

    db = get_db()
    # Clear old graph data
    db.run("MATCH (n) DETACH DELETE n")

    # Create nodes for each sentence
    for i, (sentence, embedding) in enumerate(zip(sentences, embeddings)):
        db.run("CREATE (s:Sentence {id: $id, text: $text, embedding: $embedding})", 
               id=i, text=sentence, embedding=embedding.tolist())

    # Create sequential relationships
    for i in range(len(sentences) - 1):
        db.run("""
            MATCH (s1:Sentence {id: $id1}), (s2:Sentence {id: $id2})
            CREATE (s1)-[:NEXT]->(s2)
        """, id1=i, id2=i+1)
        
    # Create similarity relationships
    similarity_threshold = 0.8
    for i in range(len(embeddings)):
        for j in range(i + 1, len(embeddings)):
            sim = cosine_similarity([embeddings[i]], [embeddings[j]])[0][0]
            if sim > similarity_threshold:
                db.run("""
                    MATCH (s1:Sentence {id: $id1}), (s2:Sentence {id: $id2})
                    CREATE (s1)-[:SIMILAR_TO {score: $score}]->(s2)
                """, id1=i, id2=j, score=sim)
    
    db.close()

@app.route('/graph_data', methods=['GET'])
def get_graph_data():
    db = get_db()
    result = db.run("""
        MATCH (n:Sentence)
        OPTIONAL MATCH (n)-[r]->(m:Sentence)
        RETURN n.id AS id, n.text AS text, m.id AS target, type(r) as type
    """)

    nodes = {}
    links = []
    for record in result:
        node_id = record["id"]
        if node_id not in nodes:
            nodes[node_id] = {"id": node_id, "text": record["text"]}
        
        if record["target"] is not None:
            links.append({"source": node_id, "target": record["target"], "type": record["type"]})
    
    # Use PCA for visualization
    all_nodes = list(nodes.values())
    
    # Ensure there are nodes to process
    if not all_nodes:
        db.close()
        return jsonify({"nodes": [], "links": []})

    embeddings = model.encode([node['text'] for node in all_nodes])
    
    if len(embeddings) > 1:
        # Ensure n_components is not greater than n_samples
        n_components = min(2, len(embeddings))
        pca = PCA(n_components=n_components)
        reduced_vectors = pca.fit_transform(embeddings)
        for i, node in enumerate(all_nodes):
            node["x"] = float(reduced_vectors[i][0]) if n_components > 0 else 0.0
            node["y"] = float(reduced_vectors[i][1]) if n_components > 1 else 0.0

    db.close()
    return jsonify({"nodes": all_nodes, "links": links})


if __name__ == '__main__':
    # Need to import PCA here for the main block
    from sklearn.decomposition import PCA
    from sklearn.metrics.pairwise import cosine_similarity
    app.run(debug=True, port=5003)
