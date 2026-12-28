"""Hashed TF-IDF with a truncated SVD for the daily reports. Needs numpy only.

0.9.0 wrote the same arrays with scikit-learn (HashingVectorizer, TruncatedSVD). Hashes, weights, component count,
random start and signs are kept, so either version can search a day that the other one stored, with the same ranking.

BLAS and LAPACK are avoided on purpose. Depending on the numpy build they start a thread per core even for these small
matrices, and their last digits vary with the number of threads. Plain loops and einsum use one core and always give
the same bytes.
"""
from functools import lru_cache
from io import BytesIO
from zipfile import ZIP_DEFLATED,ZIP_STORED,ZipFile,ZipInfo

WIDTH=4096
MASK=0xffffffff


def murmur3(data):
    """MurmurHash3 x86 32 bit with seed 0, unsigned."""
    h=0
    end=len(data)&~3
    for i in range(0,end,4):
        k=int.from_bytes(data[i:i+4],'little')*0xcc9e2d51&MASK
        h^=(k<<15|k>>17)*0x1b873593&MASK
        h=((h<<13|h>>19)*5+0xe6546b64)&MASK
    k=int.from_bytes(data[end:],'little')*0xcc9e2d51&MASK
    h^=(k<<15|k>>17)*0x1b873593&MASK
    h^=len(data)
    h=(h^h>>16)*0x85ebca6b&MASK
    h=(h^h>>13)*0xc2b2ae35&MASK
    return h^h>>16


@lru_cache(maxsize=1<<17)
def bucket(token):
    # scikit-learn takes abs() of the signed hash and defines abs(-2**31) as 2**31.
    h=murmur3(token.encode())
    return min(h,MASK+1-h)%WIDTH


def counts(texts,tokenize):
    """Token counts per bucket as CSR arrays (values, indices, indptr) with sorted, unique indices."""
    import numpy as np
    values=[];indices=[]
    for text in texts:
        row=np.bincount(np.fromiter(map(bucket,tokenize(text)),np.int64),minlength=WIDTH)
        used=np.flatnonzero(row)
        values.append(row[used].astype(float));indices.append(used.astype(np.int32))
    return np.concatenate(values),np.concatenate(indices),np.cumsum([0,*map(len,indices)],dtype=np.int32)


def product(values,indices,indptr,vectors):
    """The sparse matrix times each of the vectors, which are the rows of the last argument."""
    import numpy as np
    result=np.zeros((len(vectors),len(indptr)-1),'float32')
    vectors=vectors.astype('float32')
    # Parts of about 2**15 entries keep the temporary arrays small enough for the processor cache.
    cuts=[*np.unique(np.searchsorted(indptr,np.arange(0,indptr[-1],1<<15))),len(indptr)-1]
    for first,last in zip(cuts,cuts[1:]):
        filled=first+np.flatnonzero(np.diff(indptr[first:last+1]))
        part=slice(indptr[first],indptr[last])
        for row,vector in zip(result,vectors):
            row[filled]=np.add.reduceat(values[part]*vector[indices[part]],indptr[filled]-part.start)
    return result.astype(float)


def orthonormal(vectors):
    """Gram-Schmidt on the rows. Rows that depend on earlier ones are left out."""
    import numpy as np
    kept=np.empty_like(vectors);n=0
    for v in vectors:
        size=np.einsum('i,i',v,v)
        for _ in range(2):v=v-np.einsum('i,ij->j',np.einsum('ij,j->i',kept[:n],v),kept[:n])
        rest=np.einsum('i,i',v,v)
        if rest>size*1e-10:
            kept[n]=v/np.sqrt(rest);n+=1
    return kept[:n]


def eigenvectors(gram):
    """Eigenvectors of a small symmetric matrix as rows, largest eigenvalue first, by Jacobi rotations."""
    import numpy as np
    count=len(gram);size=count+count%2
    a=np.zeros((size,size));a[:count,:count]=gram
    turn=np.eye(size);seats=np.arange(size)
    for _ in range(30):
        if np.abs(a-np.diag(np.diag(a))).max()<=1e-12*np.abs(a).max():break
        # Round robin: each round rotates size/2 separate pairs at once, and a sweep brings every pair together once.
        for _ in range(size-1):
            p,q=seats[:size//2],seats[:size//2-1:-1]
            gap=a[q,q]-a[p,p]
            angle=np.arctan2(np.where(gap<0,-2,2)*a[p,q],np.abs(gap))/2
            c,s=np.cos(angle)[:,None],np.sin(angle)[:,None]
            for m in (a,a.T,turn):m[p],m[q]=c*m[p]-s*m[q],s*m[p]+c*m[q]
            seats=np.concatenate((seats[:1],seats[-1:],seats[1:-1]))
    return turn[np.argsort(-np.diag(a)[:count],kind='stable'),:count]


def truncated_svd(values,indices,indptr,k):
    """The k leading right singular vectors and the rows expressed in them, by randomized subspace iteration."""
    import numpy as np
    count=len(indptr)-1
    order=np.argsort(indices,kind='stable')
    rows=(values,indices.astype(np.intp),indptr)
    columns=(values[order],np.repeat(np.arange(count),np.diff(indptr))[order],np.cumsum([0,*np.bincount(indices,minlength=WIDTH)]))
    # Same random start as scikit-learn: one weight per row, or one per column if there are more rows than columns.
    start=np.random.RandomState(0).normal(size=(min(count,WIDTH),k+10)).T
    q=start if count>=WIDTH else orthonormal(product(*columns,start))
    for _ in range(4+(count>=WIDTH)):q=orthonormal(product(*columns,product(*rows,q)))
    if len(q)<k:
        # Repeated passages leave fewer directions than components. Unrelated ones fill the rest, as in a QR, because
        # in a space of one or two directions every query with a common word would count as a perfect topic match.
        spare=np.random.RandomState(1).normal(size=(k-len(q),WIDTH))*(np.diff(columns[2])>0)
        q=orthonormal(np.concatenate((q,spare)))
    latent=product(*rows,q)
    turn=eigenvectors(np.einsum('ij,kj->ik',latent,latent))[:k]
    basis=np.einsum('ij,jk->ik',turn,q)
    sign=np.where(basis[np.arange(k),np.abs(basis).argmax(axis=1)]<0,-1,1)
    return basis*sign[:,None],np.einsum('ij,jk->ki',turn,latent)*sign


def encode(texts,tokenize):
    """A day as it is stored: an npz file with values, indices, indptr, idf, basis and latent."""
    import numpy as np
    values,indices,indptr=counts(texts,tokenize)
    rows=np.repeat(np.arange(len(texts),dtype=np.int32),np.diff(indptr))
    seen=np.bincount(indices,minlength=WIDTH)
    idf=np.log((1+len(texts))/(1+seen))+1
    values=(1+np.log(values))*idf[indices]
    values/=np.sqrt(np.bincount(rows,values*values))[rows]
    values=values.astype('float32')
    k=min(48,len(texts)-1,int(np.count_nonzero(seen))-1)
    basis=np.empty((0,WIDTH));latent=np.empty((len(texts),0))
    if k>=2:
        basis,latent=truncated_svd(values,indices,indptr,k)
        size=np.sqrt(np.einsum('ij,ij->i',latent,latent))
        latent/=np.where(size>0,size,1)[:,None]
    out=BytesIO()
    with ZipFile(out,'w') as archive:
        # Float mantissas hardly shrink, but unpacking them took most of the time of a search.
        for name,array in dict(values=values,indices=indices,indptr=indptr,idf=idf,basis=basis,latent=latent).items():
            member=ZipInfo(name+'.npy')
            member.compress_type=ZIP_STORED if array.dtype.kind=='f' else ZIP_DEFLATED
            with archive.open(member,'w') as stream:
                np.lib.format.write_array(stream,array.astype('float32') if array.dtype.kind=='f' else array)
    return out.getvalue()


def query_values(text,tokenize):
    import numpy as np
    values,indices,_=counts([text],tokenize)
    query=np.zeros(WIDTH)
    query[indices]=1+np.log(values)
    return query


def scores(query,matrix):
    """Similarity of every stored passage: 0.6 x shared words + 0.4 x shared topics."""
    import numpy as np
    def unit(v):return v/(np.sqrt(np.einsum('i,i',v,v)) or 1)
    with np.load(BytesIO(matrix),allow_pickle=False) as day:
        query=unit(query*day['idf'])
        lengths=np.diff(day['indptr'])
        rows=np.repeat(np.arange(len(lengths)),lengths)
        result=np.bincount(rows,day['values']*query[day['indices']],len(lengths))
        basis=day['basis']
        if basis.size:
            used=np.flatnonzero(query)
            topics=unit(np.einsum('ij,j->i',basis[:,used],query[used]))
            result=.6*result+.4*np.einsum('ij,j->i',day['latent'],topics)
    return result
