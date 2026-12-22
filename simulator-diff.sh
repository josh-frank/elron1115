# Find the merge base (common ancestor)
BASE=$(git merge-base master simulator2)

# Files changed on the branch since the merge base
git diff --name-only $BASE simulator2

# Files changed on master since the merge base
git diff --name-only $BASE master

# Intersection — should be EMPTY if truly disjoint
comm -12 <(git diff --name-only $BASE simulator2 | sort) \
         <(git diff --name-only $BASE master | sort)