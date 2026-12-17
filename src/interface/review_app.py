"""Independent blind-label page. Input must be anonymized by B."""
import json
import streamlit as st

st.set_page_config(page_title='Independent review')
st.title('Independent review')
st.caption('Review selection first. Submit and lock selection labels before opening explanation materials. Upload only B-anonymized review packages.')
phase=st.selectbox('Review phase',['Selection','Explanation'])
reviewer=st.text_input('Anonymous reviewer ID')
source=st.file_uploader('Anonymized package (JSON)',type=['json'])
if source:
    try:
        data=json.loads(source.getvalue())
        if data['phase']!=phase.lower():
            raise ValueError('Package phase does not match')
        if phase=='Explanation' and not data.get('selection_lock_id'):
            raise ValueError('Explanation package requires selection_lock_id from B')
        rows=data['items']
        if not isinstance(rows,list) or len({r['blind_id'] for r in rows})!=len(rows):
            raise ValueError('Invalid or duplicate review items')
        labels=[]
        for row in rows:
            st.subheader(row['blind_id'])
            # Explicit display whitelist excludes ranks, algorithm, selection labels and scores.
            st.text(row['task'])
            if phase=='Selection':
                st.text(row.get('profile_summary',''))
                st.text(row['verification_material'])
                label=st.radio('Task suitability',[0,1,2],key=row['blind_id'])
            else:
                st.text(row['claim'])
                st.text(row['quote'])
                st.text(row['variant_context'])
                label=st.selectbox('Claim support',['supported','unsupported','uncertain'],key=row['blind_id'])
            reason=st.text_input('Judging note',key='note_'+row['blind_id'])
            labels.append(dict(blind_id=row['blind_id'],label=label,note=reason))
        if reviewer:
            st.download_button('Download independent labels',json.dumps(dict(phase=data['phase'],release_id=data['release_id'],reviewer=reviewer,selection_lock_id=data.get('selection_lock_id'),labels=labels),indent=2),file_name='labels_c_'+data['phase']+'.json')
    except (ValueError,KeyError,TypeError):
        st.error('Invalid review package. Check phase, IDs and required fields.')
