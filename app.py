# app.py
"""
Flask API for RAG Assistant - Phase 3: Web API Service
Deploy the RAG system as a web service with REST API endpoints.
"""

from flask import Flask, request, jsonify, render_template
from flask_cors import CORS
import os
from pathlib import Path
from dotenv import load_dotenv
from werkzeug.utils import secure_filename

# Import our RAG components
from src.rag import get_embeddings, get_llm, is_technical_question
from src.general_responses import get_general_response
from langchain_community.vectorstores import FAISS
from langchain_core.documents import Document
from src.utils import sanitize_text, chunk_documents, get_env
from langchain_community.document_loaders import PyPDFLoader, TextLoader
from langchain_community.document_loaders.unstructured import UnstructuredFileLoader

load_dotenv()

app = Flask(__name__,
            template_folder='templates',
            static_folder='static')
CORS(app)  # Enable CORS for web access

# Global variables for the RAG system
STORE_DIR = Path("store/faiss")
UPLOAD_DIR = Path("data/uploads")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_EXTENSIONS = {'pdf', 'txt', 'md', 'markdown'}

embeddings = None
vs = None
llm = None
retriever = None

def initialize_rag():
    """Initialize the RAG system components"""
    global embeddings, vs, llm, retriever

    if not STORE_DIR.exists():
        raise RuntimeError("FAISS store not found. Run: python src/build_index.py")

    embeddings = get_embeddings()
    vs = FAISS.load_local(str(STORE_DIR), embeddings, allow_dangerous_deserialization=True)
    retriever = vs.as_retriever(search_kwargs={"k": 4})
    llm = get_llm()

# Initialize on startup
initialize_rag()

@app.route('/', methods=['GET'])
def index():
    """Serve the web interface"""
    return render_template('index.html')

@app.route('/health', methods=['GET'])
def health_check():
    """Health check endpoint"""
    return jsonify({
        "status": "healthy",
        "message": "RAG Assistant API is running",
        "version": "4.0.2",
        "topics": ["machine learning", "web development", "data science", "cloud computing"]
    })

@app.route('/health-ui', methods=['GET'])
def health_ui():
    """Health check UI page"""
    return render_template('health.html')

@app.route('/ask', methods=['POST'])
def ask_question():
    """Main endpoint for asking questions"""
    try:
        # Get question from request
        data = request.get_json()
        if not data or 'question' not in data:
            return jsonify({
                "error": "Missing question parameter",
                "usage": {"question": "Your question here"}
            }), 400

        question = data['question'].strip()
        if not question:
            return jsonify({
                "error": "Question cannot be empty"
            }), 400

        # Determine question type
        question_type = "technical" if is_technical_question(question) else "general"

        # Get answer based on question type
        if question_type == "technical":
            # Use RAG for technical questions
            docs = retriever.get_relevant_documents(question)

            # Check if we have relevant documents
            relevant_docs = []
            query_words = set(question.lower().split())
            for doc in docs:
                content_lower = doc.page_content.lower()
                if any(word in content_lower for word in query_words if len(word) > 2):
                    relevant_docs.append(doc)

            if not relevant_docs:
                answer = get_general_response(question)
                sources = []
            else:
                # Generate answer from relevant docs
                if llm is None:
                    # Local mode
                    combined = " ".join([d.page_content for d in relevant_docs[:3]])[:1000]
                    answer = f"Based on my knowledge: {sanitize_text(combined)}"
                else:
                    # Use LLM for synthesis
                    from langchain.prompts import PromptTemplate
                    from langchain.chains import LLMChain

                    prompt = PromptTemplate.from_template(
                        "You are a knowledgeable assistant. Answer the question using ONLY the provided context.\n"
                        "Structure your answer clearly with:\n"
                        "1. Direct answer to the question\n"
                        "2. Key supporting details\n"
                        "3. Source references\n\n"
                        "Question: {question}\n\n"
                        "Context:\n{context}\n\n"
                        "Answer:"
                    )

                    context = "\n\n---\n\n".join([f"Source: {d.metadata.get('source', 'Unknown')}\n{d.page_content}" for d in relevant_docs[:3]])
                    chain = LLMChain(llm=llm, prompt=prompt)
                    answer = chain.run(question=question, context=context)

                # Format sources
                sources = []
                for i, doc in enumerate(relevant_docs[:3], 1):
                    meta = doc.metadata or {}
                    sources.append({
                        "id": i,
                        "source": Path(meta.get("source", "unknown")).name,
                        "page": meta.get("page", "N/A"),
                        "preview": doc.page_content[:100].replace('\n', ' ')
                    })
        else:
            # Use ChatGPT for general questions (not technical)
            if llm is None:
                # Local mode - use predefined responses
                answer = get_general_response(question)
            else:
                # Use ChatGPT with higher temperature for creative answers
                from langchain_openai import ChatOpenAI
                from langchain.prompts import PromptTemplate
                from langchain.chains import LLMChain
                
                # Use higher temperature (0.7) for general questions for varied responses
                creative_llm = ChatOpenAI(model="gpt-4o-mini", temperature=0.7, api_key=get_env("OPENAI_API_KEY"))
                prompt = PromptTemplate.from_template("Answer this question concisely: {question}")
                chain = LLMChain(llm=creative_llm, prompt=prompt)
                answer = chain.run(question=question)
            sources = []

        return jsonify({
            "question": question,
            "answer": sanitize_text(answer),
            "question_type": question_type,
            "sources": sources,
            "source_count": len(sources)
        })

    except Exception as e:
        app.logger.error(f"Error processing question: {e}")
        return jsonify({
            "error": "Internal server error",
            "message": str(e)
        }), 500

@app.route('/topics', methods=['GET'])
def get_topics():
    """Get available topics"""
    return jsonify({
        "topics": [
            {
                "name": "Machine Learning",
                "description": "AI, algorithms, models, training",
                "examples": ["What is supervised learning?", "How does neural network work?"]
            },
            {
                "name": "Web Development",
                "description": "Frontend, backend, frameworks, APIs",
                "examples": ["How does React work?", "What is Node.js?"]
            },
            {
                "name": "Data Science",
                "description": "Analysis, visualization, statistics",
                "examples": ["What is data cleaning?", "How to use pandas?"]
            },
            {
                "name": "Cloud Computing",
                "description": "AWS, Azure, deployment, scalability",
                "examples": ["What is serverless?", "How does Docker work?"]
            }
        ]
    })

def allowed_file(filename):
    """Check if file extension is allowed"""
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

@app.route('/upload', methods=['POST'])
def upload_document():
    """Upload and process a document into the vector store"""
    global vs, retriever
    
    try:
        # Check if file is in request
        if 'file' not in request.files:
            return jsonify({"error": "No file provided"}), 400
        
        file = request.files['file']
        
        if file.filename == '':
            return jsonify({"error": "No file selected"}), 400
        
        if not allowed_file(file.filename):
            return jsonify({
                "error": f"Invalid file type. Allowed: {', '.join(ALLOWED_EXTENSIONS)}"
            }), 400
        
        # Save file securely
        filename = secure_filename(file.filename)
        filepath = UPLOAD_DIR / filename
        file.save(str(filepath))
        
        app.logger.info(f"Processing uploaded file: {filename}")
        
        # Load document based on file type
        ext = filepath.suffix.lower()
        if ext == '.pdf':
            loader = PyPDFLoader(str(filepath))
        elif ext in ['.txt', '.md', '.markdown']:
            loader = TextLoader(str(filepath), encoding='utf-8')
        else:
            loader = UnstructuredFileLoader(str(filepath))
        
        documents = loader.load()
        
        if not documents:
            return jsonify({"error": "No content extracted from file"}), 400
        
        # Chunk documents
        chunks = chunk_documents(documents)
        
        # Add to vector store
        vs.add_documents(chunks)
        
        # Save updated vector store
        vs.save_local(str(STORE_DIR))
        
        # Reload to ensure consistency across workers
        initialize_rag()
        
        app.logger.info(f"Successfully added {len(chunks)} chunks from {filename}")
        
        return jsonify({
            "status": "success",
            "message": f"Document '{filename}' processed successfully",
            "filename": filename,
            "chunks_added": len(chunks),
            "total_documents": len(documents)
        }), 200
    
    except Exception as e:
        app.logger.error(f"Error processing upload: {e}")
        return jsonify({
            "error": "Failed to process document",
            "message": str(e)
        }), 500

@app.errorhandler(404)
def not_found(error):
    return jsonify({"error": "Endpoint not found"}), 404

@app.errorhandler(500)
def internal_error(error):
    return jsonify({"error": "Internal server error"}), 500

if __name__ == '__main__':
    # Development server
    app.run(
        host='0.0.0.0',
        port=int(os.getenv('PORT', 5000)),
        debug=os.getenv('FLASK_DEBUG', 'False').lower() == 'true'
    )
