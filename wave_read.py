"""Read-only Wave business and account discovery; API schema must be verified live."""
import os
from connectors import graphql
def query(document,variables=None):
    return graphql("https://gql.waveapps.com/graphql/public",{"Authorization":"Bearer "+os.environ["WAVE_ACCESS_TOKEN"]},document,variables)
def accounts(business_id):
    page=1
    while True:
        data=query("""query($id:ID!,$page:Int!){business(id:$id){accounts(page:$page,pageSize:50){pageInfo{currentPage totalPages} edges{node{id name}}}}}""",{"id":business_id,"page":page})["business"]["accounts"]
        yield from (e["node"] for e in data["edges"])
        if page>=data["pageInfo"]["totalPages"]: break
        page+=1
