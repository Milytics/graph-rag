#!/bin/bash

# A script to stop, remove, and recreate the local Neo4j Docker container.

# Stop the existing container if it's running
if [ $(docker ps -q -f name=neo4j-local) ]; then
    echo "Stopping neo4j-local container..."
    docker stop neo4j-local
fi

# Remove the stopped container if it exists
if [ $(docker ps -aq -f name=neo4j-local) ]; then
    echo "Removing neo4j-local container..."
    docker rm neo4j-local
fi

# Start a new container
echo "Starting new neo4j-local container..."
docker run \
    --name neo4j-local \
    -p 7474:7474 \
    -p 7687:7687 \
    -e NEO4J_AUTH=neo4j/password \  # change the password and store it in the .env file
    -v $HOME/neo4j/data:/data \
    -v $HOME/neo4j/plugins:/plugins \
    -d \
    --memory="4g" \
    neo4j:latest

echo "Container neo4j-local has been recreated."

